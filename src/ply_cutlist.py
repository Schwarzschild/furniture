#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import random
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable


@dataclass(frozen=True)
class PartSpec:
    name: str
    width: float
    height: float
    qty: int
    can_rotate: bool = False


@dataclass(frozen=True)
class PartInstance:
    name: str
    width: float
    height: float
    can_rotate: bool
    index: int


@dataclass
class Placement:
    instance: PartInstance
    x: float
    y: float
    width: float
    height: float
    rotated: bool


@dataclass
class Row:
    y: float
    height: float
    x_cursor: float = 0.0
    placements: list[Placement] = field(default_factory=list)

    def can_fit(self, width: float, height: float, sheet_width: float, kerf: float) -> bool:
        if height > self.height:
            return False
        next_x = self.x_cursor if not self.placements else self.x_cursor + kerf
        return next_x + width <= sheet_width + 1e-9

    def place(self, placement: Placement, kerf: float) -> None:
        if self.placements:
            self.x_cursor += kerf
        placement.x = self.x_cursor
        placement.y = self.y
        self.placements.append(placement)
        self.x_cursor += placement.width


@dataclass
class Sheet:
    index: int
    width: float
    height: float
    kerf: float
    rows: list[Row] = field(default_factory=list)

    def try_place(self, instance: PartInstance) -> Placement | None:
        candidates = [(instance.width, instance.height, False)]
        if instance.can_rotate and abs(instance.width - instance.height) > 1e-9:
            candidates.append((instance.height, instance.width, True))

        # Place in existing rows first.
        for row in self.rows:
            for w, h, rotated in candidates:
                if row.can_fit(w, h, self.width, self.kerf):
                    placement = Placement(instance=instance, x=0.0, y=0.0, width=w, height=h, rotated=rotated)
                    row.place(placement, self.kerf)
                    return placement

        # Add a new row if needed.
        current_used_height = 0.0
        if self.rows:
            current_used_height = self.rows[-1].y + self.rows[-1].height

        for w, h, rotated in sorted(candidates, key=lambda c: c[1]):
            new_row_y = current_used_height + (self.kerf if self.rows else 0.0)
            if new_row_y + h <= self.height + 1e-9 and w <= self.width + 1e-9:
                row = Row(y=new_row_y, height=h)
                self.rows.append(row)
                placement = Placement(instance=instance, x=0.0, y=0.0, width=w, height=h, rotated=rotated)
                row.place(placement, self.kerf)
                return placement

        return None

    @property
    def placements(self) -> list[Placement]:
        out: list[Placement] = []
        for row in self.rows:
            out.extend(row.placements)
        return out

    @property
    def used_area(self) -> float:
        return sum(p.width * p.height for p in self.placements)

    @property
    def area(self) -> float:
        return self.width * self.height


@dataclass(frozen=True)
class RunConfig:
    conf_path: Path
    title: str
    units: str
    sheet_width: float
    sheet_height: float
    kerf: float
    opt_iterations: int
    seed: int
    output_tex: Path
    output_report: Path


def parse_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "y"}


def parse_conf_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line_no, raw_line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"Invalid config line {line_no} in {path}: expected key=value")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            raise ValueError(f"Invalid config line {line_no} in {path}: empty key")
        values[key] = value
    return values


def resolve_conf_path(conf_arg: str) -> Path:
    conf_path = Path(conf_arg)
    if conf_path.suffix != ".conf":
        conf_path = conf_path.with_suffix(".conf")
    if not conf_path.is_absolute():
        conf_path = Path.cwd() / conf_path
    return conf_path.resolve()


def resolve_cuts_path(cuts_arg: str) -> Path:
    cuts_path = Path(cuts_arg)
    if cuts_path.is_absolute():
        return cuts_path
    direct = (Path.cwd() / cuts_path).resolve()
    if direct.exists():
        return direct
    in_data = (Path.cwd() / "data" / cuts_path).resolve()
    return in_data


def resolve_project_paths(project_name: str) -> tuple[Path, Path, Path, Path]:
    project_dir = (Path.cwd() / "projects" / project_name).resolve()
    cuts_path = (project_dir / f"{project_name}.csv").resolve()
    output_tex = (project_dir / "layout.tex").resolve()
    output_report = (project_dir / "report.md").resolve()
    return project_dir, cuts_path, output_tex, output_report


def clean_project_outputs(project_dir: Path) -> list[Path]:
    removable = [
        "layout.tex",
        "report.md",
        "layout.pdf",
        "layout.log",
        "layout.aux",
        "layout.out",
        "layout.fls",
        "layout.fdb_latexmk",
    ]
    removed: list[Path] = []
    for name in removable:
        path = project_dir / name
        if path.exists():
            path.unlink()
            removed.append(path)
    return removed


def compile_pdf(tex_path: Path) -> Path:
    output_dir = tex_path.parent
    try:
        subprocess.run(
            [
                "pdflatex",
                "-interaction=nonstopmode",
                "-output-directory",
                str(output_dir),
                str(tex_path),
            ],
            check=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("pdflatex not found. Install LaTeX to enable PDF output.") from exc
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(f"pdflatex failed for {tex_path}") from exc
    return tex_path.with_suffix(".pdf")


def load_run_config(conf_arg: str) -> RunConfig:
    conf_path = resolve_conf_path(conf_arg)
    if not conf_path.exists():
        raise ValueError(f"Config file not found: {conf_path}")

    values = parse_conf_file(conf_path)
    required = {
        "units",
        "sheet_width",
        "sheet_height",
        "kerf",
        "opt_iterations",
        "seed",
        "output_tex",
        "output_report",
    }
    missing = sorted(required - set(values))
    if missing:
        raise ValueError(f"Missing required config keys in {conf_path.name}: {', '.join(missing)}")

    title = values.get("title") or values.get("project_name") or "Plywood Cut Layout"
    base_dir = conf_path.parent
    output_tex = Path(values["output_tex"])
    if not output_tex.is_absolute():
        output_tex = (base_dir / output_tex).resolve()
    output_report = Path(values["output_report"])
    if not output_report.is_absolute():
        output_report = (base_dir / output_report).resolve()

    return RunConfig(
        conf_path=conf_path,
        title=title,
        units=values["units"],
        sheet_width=float(values["sheet_width"]),
        sheet_height=float(values["sheet_height"]),
        kerf=float(values["kerf"]),
        opt_iterations=int(values["opt_iterations"]),
        seed=int(values["seed"]),
        output_tex=output_tex,
        output_report=output_report,
    )


def read_cutlist(path: Path) -> list[PartSpec]:
    specs: list[PartSpec] = []
    with path.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        required = {"part", "width", "height", "qty"}
        missing = required - set(reader.fieldnames or [])
        if missing:
            missing_csv = ", ".join(sorted(missing))
            raise ValueError(f"Missing required CSV columns: {missing_csv}")

        for row in reader:
            name = (row.get("part") or "").strip()
            if not name:
                raise ValueError("CSV contains a row with empty part name")
            width = float(row["width"])
            height = float(row["height"])
            qty = int(row["qty"])
            can_rotate = parse_bool(row.get("can_rotate", "false"))
            if width <= 0 or height <= 0 or qty <= 0:
                raise ValueError(f"Invalid dimensions/qty for part '{name}'")
            specs.append(PartSpec(name=name, width=width, height=height, qty=qty, can_rotate=can_rotate))
    return specs


def expand_instances(specs: Iterable[PartSpec]) -> list[PartInstance]:
    instances: list[PartInstance] = []
    for spec in specs:
        for idx in range(1, spec.qty + 1):
            instances.append(
                PartInstance(
                    name=spec.name,
                    width=spec.width,
                    height=spec.height,
                    can_rotate=spec.can_rotate,
                    index=idx,
                )
            )
    # Default heuristic used before optimizer modes are tried.
    instances.sort(key=lambda p: (max(p.width, p.height), p.width * p.height), reverse=True)
    return instances


def ordered_instances(instances: list[PartInstance], mode: str, rng: random.Random) -> list[PartInstance]:
    out = list(instances)
    if mode == "max_edge":
        out.sort(key=lambda p: (max(p.width, p.height), p.width * p.height), reverse=True)
    elif mode == "area":
        out.sort(key=lambda p: (p.width * p.height, max(p.width, p.height)), reverse=True)
    elif mode == "height":
        out.sort(key=lambda p: (p.height, p.width * p.height), reverse=True)
    elif mode == "width":
        out.sort(key=lambda p: (p.width, p.width * p.height), reverse=True)
    elif mode == "jitter":
        out.sort(
            key=lambda p: (p.width * p.height) * (1 + rng.uniform(-0.08, 0.08)),
            reverse=True,
        )
    else:
        raise ValueError(f"Unknown ordering mode: {mode}")
    return out


def pack(instances: list[PartInstance], sheet_width: float, sheet_height: float, kerf: float) -> list[Sheet]:
    sheets: list[Sheet] = []
    for instance in instances:
        placed = False
        for sheet in sheets:
            if sheet.try_place(instance) is not None:
                placed = True
                break
        if placed:
            continue

        new_sheet = Sheet(index=len(sheets) + 1, width=sheet_width, height=sheet_height, kerf=kerf)
        if new_sheet.try_place(instance) is None:
            raise ValueError(
                f"Part '{instance.name}' ({instance.width} x {instance.height}) cannot fit on sheet {sheet_width} x {sheet_height}."
            )
        sheets.append(new_sheet)

    return sheets


def pack_score(sheets: list[Sheet]) -> tuple[int, float]:
    total_sheet_area = sum(s.area for s in sheets)
    total_used_area = sum(s.used_area for s in sheets)
    waste = total_sheet_area - total_used_area
    return (len(sheets), waste)


def optimize_pack(
    instances: list[PartInstance],
    sheet_width: float,
    sheet_height: float,
    kerf: float,
    iterations: int,
    seed: int,
) -> list[Sheet]:
    rng = random.Random(seed)
    modes = ("max_edge", "area", "height", "width", "jitter")

    best_sheets: list[Sheet] | None = None
    best_score: tuple[int, float] | None = None

    for idx in range(max(1, iterations)):
        mode = modes[idx % len(modes)]
        ordered = ordered_instances(instances, mode=mode, rng=rng)
        candidate = pack(ordered, sheet_width=sheet_width, sheet_height=sheet_height, kerf=kerf)
        score = pack_score(candidate)
        if best_score is None or score < best_score:
            best_score = score
            best_sheets = candidate

    if best_sheets is None:
        raise RuntimeError("Packing optimizer failed to produce a layout")
    return best_sheets


def latex_escape(text: str) -> str:
    escaped = text
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
    }
    for src, dst in replacements.items():
        escaped = escaped.replace(src, dst)
    return escaped


def tikz_doc(sheets: list[Sheet], specs: list[PartSpec], units: str, title: str) -> str:
    scale = 0.12  # keep large sheets readable on page
    per_sheet_x_gap = 8.0
    header = [
        r"\documentclass{article}",
        r"\usepackage[margin=0.5in]{geometry}",
        r"\usepackage{tikz}",
        r"\usepackage{booktabs}",
        r"\begin{document}",
        f"\\section*{{{latex_escape(title)}}}",
        r"\subsection*{Cut List}",
        r"\begin{tabular}{lrrr}",
        r"\toprule",
        r"Part & Width & Height & Qty \\",
        r"\midrule",
    ]

    for spec in specs:
        header.append(
            f"{latex_escape(spec.name)} & {spec.width:g} {latex_escape(units)} & {spec.height:g} {latex_escape(units)} & {spec.qty} \\\\"
        )

    header += [
        r"\bottomrule",
        r"\end{tabular}",
        r"\subsection*{Layout}",
        r"\begin{tikzpicture}[x=1cm,y=1cm]",
    ]

    body: list[str] = []
    x_offset = 0.0
    for sheet in sheets:
        w = sheet.width * scale
        h = sheet.height * scale
        body.append(f"\\draw[thick] ({x_offset:.4f},0) rectangle ({x_offset + w:.4f},{h:.4f});")
        body.append(
            f"\\node[anchor=west,font=\\small] at ({x_offset:.4f},{h + 0.5:.4f}) {{Sheet {sheet.index}: {sheet.width:g}x{sheet.height:g} {latex_escape(units)}}};"
        )
        for p in sheet.placements:
            x1 = x_offset + p.x * scale
            y1 = p.y * scale
            x2 = x1 + p.width * scale
            y2 = y1 + p.height * scale
            body.append(f"\\draw ({x1:.4f},{y1:.4f}) rectangle ({x2:.4f},{y2:.4f});")
            rot_tag = " R" if p.rotated else ""
            label = f"{latex_escape(p.instance.name)} {p.instance.index}\\\\{p.width:g}x{p.height:g}{rot_tag}"
            body.append(f"\\node[font=\\tiny,align=center] at ({(x1 + x2) / 2:.4f},{(y1 + y2) / 2:.4f}) {{{label}}};")

        x_offset += w + per_sheet_x_gap

    footer = [r"\end{tikzpicture}", r"\end{document}"]
    return "\n".join(header + body + footer) + "\n"


def report_markdown(specs: list[PartSpec], sheets: list[Sheet], units: str, kerf: float) -> str:
    total_sheet_area = sum(s.area for s in sheets)
    total_used_area = sum(s.used_area for s in sheets)
    utilization = (100.0 * total_used_area / total_sheet_area) if total_sheet_area else 0.0

    lines = [
        "# Cut Optimization Report",
        "",
        "## Summary",
        f"- Sheets used: {len(sheets)}",
        f"- Total used area: {total_used_area:.2f} {units}^2",
        f"- Total sheet area: {total_sheet_area:.2f} {units}^2",
        f"- Utilization: {utilization:.2f}%",
        f"- Kerf: {kerf:g} {units}",
        "",
        "## Part List",
        "",
        "| Part | Width | Height | Qty | Rotatable |",
        "|---|---:|---:|---:|---|",
    ]

    for spec in specs:
        lines.append(
            f"| {spec.name} | {spec.width:g} {units} | {spec.height:g} {units} | {spec.qty} | {'yes' if spec.can_rotate else 'no'} |"
        )

    lines.extend(
        [
            "",
            "## Sheets",
            "",
            "| Sheet | Used Area | Total Area | Utilization | Part Count |",
            "|---:|---:|---:|---:|---:|",
        ]
    )

    for sheet in sheets:
        pct = (100.0 * sheet.used_area / sheet.area) if sheet.area else 0.0
        lines.append(
            f"| {sheet.index} | {sheet.used_area:.2f} {units}^2 | {sheet.area:.2f} {units}^2 | {pct:.2f}% | {len(sheet.placements)} |"
        )

    return "\n".join(lines) + "\n"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Pack plywood cut list and generate a TikZ layout.")
    parser.add_argument(
        "--conf",
        default="conf/ply4x8",
        help="Config name or path (default: conf/ply4x8; resolves .conf automatically)",
    )
    parser.add_argument("--cuts", help="Cuts CSV path or file name (searched in cwd and data/)")
    parser.add_argument("--project", help="Project name under projects/<name>/ (uses <name>.csv and writes outputs there)")
    parser.add_argument("--clean", action="store_true", help="With --project, remove generated output files and exit")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    if not args.cuts and not args.project:
        raise ValueError("Provide either --cuts or --project")
    if args.cuts and args.project:
        raise ValueError("Use only one of --cuts or --project")

    cfg = load_run_config(args.conf)
    if args.project:
        project_dir, cuts_path, project_output_tex, project_output_report = resolve_project_paths(args.project)
        if not project_dir.exists():
            raise ValueError(f"Project directory not found: {project_dir}")
        if args.clean:
            removed = clean_project_outputs(project_dir)
            print(f"Cleaned project: {project_dir}")
            if removed:
                for path in removed:
                    print(f"Removed: {path}")
            else:
                print("No generated output files found to remove.")
            return
        if not cuts_path.exists():
            raise ValueError(f"Project cuts CSV not found: {cuts_path}")
        output_tex = project_output_tex
        output_report = project_output_report
        title = args.project
    else:
        cuts_path = resolve_cuts_path(args.cuts)
        if not cuts_path.exists():
            raise ValueError(f"Cuts CSV not found: {cuts_path}")
        output_tex = cfg.output_tex
        output_report = cfg.output_report
        title = cfg.title

    specs = read_cutlist(cuts_path)
    instances = expand_instances(specs)
    sheets = optimize_pack(
        instances,
        sheet_width=cfg.sheet_width,
        sheet_height=cfg.sheet_height,
        kerf=cfg.kerf,
        iterations=cfg.opt_iterations,
        seed=cfg.seed,
    )
    tex = tikz_doc(sheets, specs=specs, units=cfg.units, title=title)
    output_tex.parent.mkdir(parents=True, exist_ok=True)
    output_tex.write_text(tex, encoding="utf-8")

    total_parts = len(instances)
    print(f"Using config: {cfg.conf_path}")
    print(f"Using cuts: {cuts_path}")
    print(f"Packed {total_parts} parts on {len(sheets)} sheet(s).")
    print(f"Wrote TikZ layout: {output_tex}")
    report = report_markdown(specs, sheets, units=cfg.units, kerf=cfg.kerf)
    output_report.parent.mkdir(parents=True, exist_ok=True)
    output_report.write_text(report, encoding="utf-8")
    print(f"Wrote report: {output_report}")
    pdf_path = compile_pdf(output_tex)
    print(f"Wrote PDF: {pdf_path}")


if __name__ == "__main__":
    main()
