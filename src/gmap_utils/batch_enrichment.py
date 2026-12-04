"""One paid start per batch, with an atomic local recovery journal.

The journal is written before POST /runs. An ambiguous start is never retried.
All subsequent remote operations are reads. Ctrl+C deliberately leaves the
remote run alone. The snapshot is immutable; only sidecars and PlaceStore change.
"""

import json
import sys
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from time import sleep
from typing import Any
from uuid import uuid4

from .apify_details import ACTOR, ACTOR_ID, details_client, place_details_input
from .place_store import PlaceStore, file_lock, read_json, write_json

TERMINAL = {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}
PHASES = {"starting", "waiting", "processing", "partial", "completed"}


def _field(value: Any, camel: str, snake: str | None = None) -> Any:
    return value.get(camel) if isinstance(value, dict) else getattr(value, snake or camel, None)


def _load_state(path: Path) -> dict[str, Any] | None:
    try:
        state = read_json(path)
    except FileNotFoundError:
        return None
    if (not isinstance(state, dict) or state.get("version") != 1
            or state.get("phase") not in PHASES
            or not isinstance(state.get("request"), dict)
            or not isinstance(state.get("urls"), list)
            or not all(isinstance(url, str) for url in state["urls"])
            or not isinstance(state.get("skipped"), int)
            or state["skipped"] < 0
            or not isinstance(state.get("input"), dict)
            or state["input"].get("startUrls") != [{"url": url} for url in state["urls"]]
            or set(state["request"]) != {
                "snapshot", "snapshotSha256", "places", "maxReviews", "language", "richDetail",
            }
            or (state["phase"] != "starting" and (
                not isinstance(state.get("runId"), str) or not state["runId"]
            ))
            or (state["phase"] == "completed" and (
                state.get("remoteStatus") != "SUCCEEDED" or not state.get("datasetId")
            ))):
        raise ValueError(f"Invalid recovery journal; preserve and inspect it: {path}")
    return state


def _remember_run(state: dict[str, Any], run: Any, path: Path) -> None:
    remote_id = _field(run, "id")
    if not remote_id or remote_id != state["runId"]:
        raise ValueError("Apify returned no run or an unexpected run ID; journal preserved.")
    state["datasetId"] = _field(run, "defaultDatasetId", "default_dataset_id")
    state["remoteStatus"] = _field(run, "status")
    state["phase"] = "processing" if state["remoteStatus"] in TERMINAL else "waiting"
    write_json(path, state)


def _attach_run(client: Any, state: dict[str, Any], run_id: str, path: Path) -> Any:
    """Verify a manually supplied run belongs to this actor and exact input."""
    if state.get("runId") and state["runId"] != run_id:
        raise ValueError("The journal already has a different run ID.")
    run = client.run(run_id).get()
    if _field(run, "actId", "act_id") != ACTOR_ID:
        raise ValueError("Recovery run does not belong to the Google Maps actor.")
    storage_id = _field(run, "defaultKeyValueStoreId", "default_key_value_store_id")
    if not storage_id:
        raise ValueError("Cannot verify recovery run INPUT: key-value store ID missing.")
    record = client.key_value_store(storage_id).get_record("INPUT")
    actual = record.get("value") if isinstance(record, dict) else None
    expected = state["input"]
    if actual != expected:
        raise ValueError("Recovery run INPUT does not match the journal; nothing changed.")
    state["runId"] = run_id
    _remember_run(state, run, path)
    return run


def _save_results(client: Any, state: dict[str, Any], store: PlaceStore, path: Path) -> dict[str, Any]:
    dataset_id = state.get("datasetId")
    if not dataset_id:
        raise ValueError("Run has no dataset ID; preserve journal and retry reading this run.")
    # Fetch fully before writing places. A paging/network failure cannot apply an
    # incomplete group (one place can span multiple records with conflicting IDs).
    records = list(client.dataset(dataset_id).iterate_items())
    groups: dict[str, list[dict[str, Any]]] = {url: [] for url in state["urls"]}
    unmatched = []
    for record in records:
        if not isinstance(record, dict) or not record:
            continue
        url = record.get("inputStartUrl")
        if isinstance(url, str) and url in groups:
            groups[url].append(record)
        else:
            unmatched.append(record)
    diagnostic = path.with_name(path.stem + ".diagnostics.json")
    write_json(diagnostic, {"runId": state["runId"], "unmatchedRecords": unmatched})
    errors = []
    succeeded = 0
    for url, group in groups.items():
        try:
            if not group:
                raise ValueError("No valid records with an exact matching inputStartUrl.")
            store.save_details(url, group)
        except Exception as error:
            errors.append({"googleMapsUrl": url, "message": str(error)})
        else:
            succeeded += 1
    complete = state["remoteStatus"] == "SUCCEEDED" and not errors and not unmatched
    report = {
        "succeeded": succeeded, "skipped": state["skipped"],
        "failed": len(errors), "errors": errors,
        "status": "completed" if complete else "partial",
        "runId": state["runId"], "datasetId": dataset_id,
        "remoteStatus": state["remoteStatus"],
        "statePath": str(path), "diagnosticsPath": str(diagnostic),
        "unmatched": len(unmatched),
    }
    state.update(phase=report["status"], report=report)
    write_json(path, state)
    return report


def enrich_batch(
    path: Path, *, places_path: Path, max_reviews: int = 100, language: str = "en",
    richDetail: bool = False, new_run: bool = False, run_id: str | None = None,
) -> dict[str, Any]:
    """Batch uncached distinct URLs, or resume an existing run before filtering.

    new_run explicitly authorizes a new paid batch after a known start. run_id
    repairs an ambiguous start only after verifying the remote actor and INPUT.
    A successful refresh can be requested with richDetail; unfinished runs always
    resume regardless of newly saved cache entries. Paths/options must match when
    resuming. Sources are never modified. No URLs to fetch requires no token.
    """
    path = path.resolve()
    store = PlaceStore(places_path)
    journal = path.with_name(path.name + ".apify.json")
    diagnostic = journal.with_name(journal.stem + ".diagnostics.json")
    protected = {path, journal, diagnostic, journal.with_name(journal.name + ".lock")}
    if store.path in protected or store.path.with_name(store.path.name + ".lock") in protected:
        raise ValueError("The snapshot, recovery sidecars and place store must use separate paths.")
    if new_run and run_id:
        raise ValueError("Use either new_run or run_id, not both.")
    source = path.read_bytes()
    snapshot = json.loads(source)
    if snapshot.get("status") != "completed" or snapshot.get("completed") is not True:
        raise ValueError("Apify enrichment requires a completed snapshot.")
    urls = list(dict.fromkeys(item["googleMapsUrl"] for item in snapshot["items"]))
    run_input = place_details_input(urls, max_reviews, language)
    # Exact URL matching must remain possible; capture already emits stripped URLs.
    if [item["url"] for item in run_input["startUrls"]] != urls:
        raise ValueError("Snapshot URLs must not contain surrounding whitespace.")
    request = {
        "snapshot": str(path), "snapshotSha256": sha256(source).hexdigest(),
        "places": str(store.path), "maxReviews": max_reviews,
        "language": language.strip(), "richDetail": richDetail,
    }
    with file_lock(journal):
        state = _load_state(journal)
        if state and state["phase"] != "completed":
            if not new_run and state["request"] != request:
                raise ValueError("Recovery settings differ. Use the original settings or --new-run.")
            if not state.get("runId") and not run_id:
                raise ValueError(
                    f"Start outcome unknown: inspect Apify Console and use --run-id ID. "
                    f"No new run was started. Journal: {journal}"
                )
        if run_id and not state:
            raise ValueError("Manual recovery requires the original recovery journal.")
        resume = state is not None and not new_run and (
            state["phase"] != "completed" or run_id is not None
        )
        if resume:
            if state["request"] != request:
                raise ValueError("Recovery settings differ; use the original settings.")
            client = details_client(max_retries=0)
            run = (_attach_run(client, state, run_id, journal) if run_id
                   else client.run(state["runId"]).get())
            _remember_run(state, run, journal)
        else:
            pending = []
            for url in urls:
                place = store.lookup(url) if not richDetail else None
                details = place.get("details") if place is not None else None
                if not isinstance(details, dict) or not details:
                    pending.append(url)
            if not pending:
                return {"succeeded": 0, "skipped": len(urls), "failed": 0, "errors": [],
                        "status": "completed"}
            client = details_client(max_retries=0)
            if state:
                # Keep old run IDs, reports and input even on explicit replacement.
                archive = journal.with_name(journal.stem + "." + uuid4().hex + ".json")
                archived = {**state}
                if "report" in archived:
                    archived["report"] = {**archived["report"], "statePath": str(archive)}
                if diagnostic.exists():
                    old_diagnostic = archive.with_name(archive.stem + ".diagnostics.json")
                    write_json(old_diagnostic, read_json(diagnostic))
                    if "report" in archived:
                        archived["report"] = {**archived["report"],
                                              "diagnosticsPath": str(old_diagnostic)}
                write_json(archive, archived)
            state = {
                "version": 1, "phase": "starting", "request": request,
                "startedAt": datetime.now(timezone.utc).isoformat(),
                "urls": pending, "skipped": len(urls) - len(pending),
                "input": place_details_input(pending, max_reviews, language),
                "runId": None, "datasetId": None, "remoteStatus": None,
            }
            write_json(journal, state)
            # No automatic POST retries: a lost response is an ambiguous start.
            try:
                run = client.actor(ACTOR).start(run_input=state["input"])
            except Exception as error:
                raise RuntimeError(
                    f"Apify start outcome unknown; no automatic retry. Inspect Console, "
                    f"then use --run-id ID with the same settings. Journal: {journal}"
                ) from error
            state["runId"] = _field(run, "id")
            _remember_run(state, run, journal)
        if state["remoteStatus"] not in TERMINAL:
            print(
                f"Apify run {state['runId']}; recovery journal: {journal}",
                flush=True, file=sys.stderr,
            )
            # get() without wait kwargs works in SDK v2 and v3. Never abort or
            # resurrect a run; terminal failures are read for partial results.
            while state["remoteStatus"] not in TERMINAL:
                sleep(2)
                run = client.run(state["runId"]).get()
                _remember_run(state, run, journal)
        return _save_results(client, state, store, journal)
