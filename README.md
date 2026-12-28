## Local Development Setup

### Prerequisites

- Python 3.13
- uv

### Install Dependencies

```bash
uv sync
```

### Set Up the Berkeley Pac-Man Environment

GameFoundry uses the UC Berkeley CS188 Pac-Man environment as
an external educational dependency.

1. Download `search.zip` from the official
   [Berkeley CS188 Project 1](https://inst.eecs.berkeley.edu/~cs188/fa26/projects/proj1/)
   page.

2. Extract the archive from the GameFoundry project root:

```bash
mkdir -p vendor
unzip ~/Downloads/search.zip -d vendor/
mv vendor/search vendor/pacman
```

The expected directory structure is:

```text
vendor/
└── pacman/
    ├── pacman.py
    ├── game.py
    └── layouts/
```

### Run Pac-Man

```bash
uv run pacman
```

To select a specific layout:

```bash
uv run pacman -l originalClassic
```

### Third-Party Attribution

The Pac-Man AI environment was developed at UC Berkeley.

- Official website: https://ai.berkeley.edu/
- [Usage policy](https://www-inst.eecs.berkeley.edu/~cs188/pacman/project_instructions.html)

The original source code and licensing notices are preserved locally.
Berkeley materials are excluded from version control.
GameFoundry does not distribute course assignment solutions.

### Tested Environment

- Python: 3.13.18
- Package manager: uv
- Berkeley Pac-Man: v1.004
- Platform: macOS