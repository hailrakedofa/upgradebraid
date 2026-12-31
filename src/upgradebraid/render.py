"""Console, JSON and JUnit views of the same evidence. No file or network I/O."""
from __future__ import annotations

import json
import re
from typing import Any
from xml.etree import ElementTree as ET

from .result import Check, Report
from .revisions import RevisionReport


def compact_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":"))


def pretty_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=True, allow_nan=False, indent=2)


def path_text(path: list[int] | tuple[int, ...]) -> str:
    return " -> ".join(str(i) for i in path)


def _display(value: object) -> str:
    return json.dumps(str(value), ensure_ascii=True)[1:-1]


def _cell(cell: dict) -> str:
    t, v = cell["type"], cell["value"]
    if t == "null":
        return "NULL"
    if t == "text":
        body = json.dumps(v, ensure_ascii=True)
    elif t == "blob":
        body = "0x" + v
    else:
        body = v
    suffix = f"... (length {cell['length']})" if cell.get("truncated") else ""
    return f"{t} {body}{suffix}"


def _fields(values: dict[str, dict]) -> str:
    return ", ".join(f"{_display(n)}={_cell(c)}" for n, c in values.items())


def brief(item: Check) -> str:
    if item.violations is not None:
        return f"{item.violations['rows']} violating row(s); expected zero"
    d = item.difference
    if d is None:
        return _display(item.reason or item.status)
    if d.get("reason") == "columns_mismatch":
        return f"columns: {compact_json(d['columns_before'])} -> {compact_json(d['columns_after'])}"
    return f"{d['changed']} changed, {d['missing']} missing, {d['extra']} extra " \
           f"({d['before_rows']} -> {d['after_rows']} rows)"


def _witness(sample: dict) -> list[str]:
    if sample["kind"] == "changed":
        fields = ", ".join(
            f"{_display(n)}: {_cell(pair['before'])} -> {_cell(pair['after'])}"
            for n, pair in sample["fields"].items())
        return [f"key [{_fields(sample['key'])}]  {fields}"]
    return [f"{sample['kind']} x{sample.get('multiplicity', 1)}: {_fields(sample['row'])}"]


def text_report(report: Report) -> str:
    cov = report.coverage()
    lines = [f"UpgradeBraid  |  {_display(report.project)}  |  target v{report.target}",
             f"{report.status.upper()}  {cov['reached_target']}/{cov['planned_routes']} routes reached target; "
             f"{cov['passed']}/{cov['planned_comparisons']} comparisons passed"]
    if cov["selected_fixtures"] != cov["declared_fixtures"]:
        lines.append(f"Filtered: {cov['selected_fixtures']} of {cov['declared_fixtures']} fixtures.")
    for f in report.fixtures:
        lines.extend(["", f"{_display(f.name)}  [from v{f.origin}]"])
        for issue in f.issues:
            lines.append(f"  {issue.status.upper()}  {issue.phase}: {_display(issue.message)}")
        for route in f.routes:
            checks_passed = sum(c.status == "pass" for c in route.checks)
            planned = sum(c.role != "reference" for c in route.checks)
            lines.append(f"  {route.status.upper():<10} {path_text(route.path)}  "
                         f"({checks_passed}/{planned} comparisons)")
            if report.input_layout and route.status != "pass":
                lines.append("    Sources: " + ", ".join(
                    f"{_display(s.file)} [{s.provider}]" for s in route.sources))
            for issue in route.issues:
                lines.append(f"    {issue.status.upper()}  {issue.phase}: {_display(issue.message)}")
            for c in route.checks:
                if c.status in {"pass", "reference"}:
                    continue
                source = ("reference route " + path_text(c.reference_path)
                          if c.role == "peer" else c.role)
                lines.append(f"    {c.status.upper()}  {_display(c.contract)} at v{c.version} "
                             f"[{source}]: {brief(c)}")
                if c.first_difference:
                    lines.append(f"      First observed change: {path_text(c.window)}"
                                 + (" (unchecked intermediate versions)" if len(c.window) > 2 else ""))
                if c.violations is not None:
                    for sample in c.violations["samples"]:
                        lines.append(f"      violation x{sample['multiplicity']}: "
                                     + _fields(sample["row"]))
                if c.difference:
                    for sample in c.difference["samples"]:
                        lines.extend("      " + x for x in _witness(sample))
    return "\n".join(lines)


def text_plan(data: dict) -> str:
    lines = [f"UpgradeBraid plan  |  {_display(data['project'])}  |  target v{data['target']}",
             "SQL has not been executed."]
    if layout := data.get("input_layout"):
        lines.append(f"SQLDelight files: {_display(layout['directory'])} "
                     f"(from v{layout['first_version']}; no code migrations declared)")
        if excluded := layout["excluded_older"]:
            lines.append(f"Excluded {len(excluded)} older migration file(s); see --format json.")
        steps = { (s["from"], s["to"]): s for f in data["fixtures"]
                  for route in f["routes"] for s in route["steps"] }
        lines.append("Selected graph sources:")
        for _, source in sorted(steps.items()):
            lines.append(f"  {source['from']} -> {source['to']}  [{source['provider']}] "
                         f"{_display(source['file'])}")
    for f in data["fixtures"]:
        lines.extend(["", f"{_display(f['name'])}  [from v{f['origin']}]"])
        for r in f["routes"]:
            checks = ", ".join(f"{_display(c['contract'])}@{c['at']}:{c['role']}"
                               for c in r["checks"])
            lines.append(f"  {path_text(r['path'])}  {checks}")
    return "\n".join(lines)


_INVALID_XML = re.compile(r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")


def _xml_text(value: object) -> str:
    return _INVALID_XML.sub(lambda m: f"\\u{ord(m.group()):04x}", str(value))


def junit(report: Report | None = None, *, config_error: str | None = None) -> bytes:
    """JUnit: each comparison is one case; failed setup also has its own case."""
    suite = ET.Element("testsuite", name=_xml_text(report.project if report else "UpgradeBraid"))
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}

    def case(group: str, name: str, status: str, message: str = "", body: str = "") -> None:
        counts["tests"] += 1
        el = ET.SubElement(suite, "testcase", classname=_xml_text(group), name=_xml_text(name))
        tag = {"fail": "failure", "incomplete": "error", "not_run": "skipped"}.get(status)
        if tag:
            counts[{"failure": "failures", "error": "errors", "skipped": "skipped"}[tag]] += 1
            node = ET.SubElement(el, tag, message=_xml_text(message))
            node.text = _xml_text(body or message)

    if config_error is not None:
        case("configuration", "load and plan", "incomplete", config_error)
    elif report is not None:
        for f in report.fixtures:
            for issue in f.issues:
                issue_name = (f"{f.name} / origin: {issue.contract} @ v{issue.version}"
                              if issue.phase == "origin" and issue.contract is not None
                              else issue.phase)
                case(f.name, issue_name, issue.status, issue.message)
            for r in f.routes:
                name = path_text(r.path)
                for issue in r.issues:
                    case(f.name, f"{name} / {issue.phase}", issue.status, issue.message)
                for item in r.checks:
                    if item.status == "reference":
                        continue  # Capturing a reference is not a passing comparison.
                    case(f.name, f"{name} / {item.contract} @ v{item.version} [{item.role}]",
                         item.status, brief(item), compact_json(item.to_dict()))
    for key, value in counts.items():
        suite.set(key, str(value))
    ET.indent(suite)
    return ET.tostring(suite, encoding="utf-8", xml_declaration=True)

def text_revisions(report: RevisionReport) -> str:
    """Report counted evidence and name sides when a comparison is incomplete."""
    cov = report.coverage()
    lines = [f"UpgradeBraid revisions | {_display(report.case.name)} | target v{report.case.target}",
             f"baseline: {_display(report.baseline['project'])} | candidate: {_display(report.candidate['project'])}",
             f"{report.status.upper()}  observations: {cov['equal']} equal, "
             f"{cov['different']} different, {cov['incomplete']} incomplete"]
    lines.extend("  " + _display(issue) for issue in report.issues)
    for f in report.fixtures:
        lines.append(f"{_display(f['name'])}: {f['status'].upper()}")
        lines.extend("  " + _display(issue) for issue in f["issues"])
        for r in f["routes"]:
            lines.append(f"  {path_text(r['path'])}: {r['status']}")
            if r["status"] == "different":
                for a, b in zip(r["baseline"], r["candidate"], strict=True):
                    if (a["file"], a["sql_sha256"]) != (b["file"], b["sql_sha256"]):
                        lines.append(f"    v{a['from']} -> v{a['to']} inputs: "
                                     f"{_display(a['file'])} [{a['sql_sha256'][:12]}] -> "
                                     f"{_display(b['file'])} [{b['sql_sha256'][:12]}]")
            for i in r["issues"]:
                lines.append(f"    {i['side']} {i['phase']}: {_display(i['message'])}")
            for o in r["observations"]:
                if o["status"] == "equal":
                    continue
                lines.append(f"    {_display(o['projection'])}: {o['status']}")
                for i in o.get("issues", []):
                    lines.append(f"      {i['side']}: {_display(i['message'])}")
                if d := o.get("difference"):
                    lines.append(f"      {d['changed']} changed, {d['missing']} missing, {d['extra']} extra")
                    for sample in d["samples"]:
                        lines.extend("      " + line for line in _witness(sample))
    return "\n".join(lines)
