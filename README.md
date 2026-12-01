# gmap-utils

Python utilities for working with Google Maps lists, using Selenium.

## Setup with Anaconda

From the project directory in Anaconda Prompt or a Conda-enabled terminal:

```sh
conda env create -f environment.yml
conda activate gmap-utils
```

If the environment already exists:

```sh
conda activate gmap-utils
python -m pip install -e .
```

Verify the installation:

```sh
python -c "import gmap_utils, selenium; print(selenium.__version__)"
```

The Python package is in `src/gmap_utils/`. Project planning is in `spec/plan.md`.
