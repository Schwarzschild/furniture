# Furniture Drawings

Optimizer + TikZ-based plywood cut layout tooling for woodworking diagrams and cut lists.

## Structure
- `src/ply_cutlist.py` main script
- `conf/ply4x8.conf` default sheet/optimizer settings
- `projects/<project>/` per-project inputs and outputs

## Quick Start

Place your project CSV at:
- `projects/lfl/lfl.csv`

Generate layout + report:

```bash
uv run src/ply_cutlist.py --project lfl
```

This command now also runs `pdflatex` and generates:
- `projects/lfl/layout.tex`
- `projects/lfl/report.md`
- `projects/lfl/layout.pdf`

Clean generated project outputs:

```bash
uv run src/ply_cutlist.py --project lfl --clean
```

## Config

Default config is `conf/ply4x8.conf` (used automatically unless `--conf` is provided).

It provides:
- `units`, `sheet_width`, `sheet_height`, `kerf`
- `opt_iterations`, `seed`
- no output/title fields; output paths are derived from input mode

## Outputs

Project mode writes outputs into the project directory:
- `projects/lfl/layout.tex`
- `projects/lfl/report.md`
- `projects/lfl/layout.pdf`

`--cuts` mode writes beside the CSV input:
- `<cuts-stem>.layout.tex`
- `<cuts-stem>.report.md`
- `<cuts-stem>.layout.pdf`
