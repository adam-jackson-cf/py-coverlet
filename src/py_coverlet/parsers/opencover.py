"""Entity-safe OpenCover XML parser matching Coverlet's OpenCover format."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

from py_coverlet.models import (
    BranchPoint,
    ClassCoverage,
    CoverageReport,
    FileCoverage,
    MethodCoverage,
    ModuleCoverage,
)
from py_coverlet.paths import normalize_coverage_path
from py_coverlet.xml_safety import local_tag, parse_xml_file, parse_xml_string


def _parse_int(value: str | None, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (ValueError, OverflowError, TypeError):
        try:
            fval = float(value)
        except (ValueError, OverflowError, TypeError):
            return default
        if not math.isfinite(fval):
            return default
        try:
            return int(fval)
        except (ValueError, OverflowError):
            return default


def _normalize_module_name(name: str) -> str:
    cleaned = name.strip()
    for suffix in (".dll", ".exe", ".DLL", ".EXE"):
        if cleaned.endswith(suffix):
            return cleaned[: -len(suffix)]
    return cleaned or "default"


def _parse_opencover_root(
    root: ET.Element,
    *,
    source_name: str = "<memory>",
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    if local_tag(root.tag) != "CoverageSession":
        raise ValueError(
            f"Expected <CoverageSession> root in OpenCover XML ({source_name}), got <{root.tag}>"
        )

    modules: dict[str, ModuleCoverage] = {}

    for child in root:
        if local_tag(child.tag) != "Modules":
            continue
        for mod_el in child:
            if local_tag(mod_el.tag) != "Module":
                continue
            if mod_el.attrib.get("skippedDueTo"):
                continue

            mod_name = "default"
            file_map: dict[str, str] = {}
            classes_el = None

            for mc in mod_el:
                mtag = local_tag(mc.tag)
                if mtag == "ModuleName" and mc.text:
                    mod_name = _normalize_module_name(mc.text)
                elif mtag == "Files":
                    for f_el in mc:
                        if local_tag(f_el.tag) == "File":
                            uid = f_el.attrib.get("uid", "").strip()
                            full_path = f_el.attrib.get("fullPath", "").strip()
                            if uid:
                                file_map[uid] = full_path
                elif mtag == "Classes":
                    classes_el = mc

            if classes_el is None:
                continue

            module = modules.setdefault(mod_name, ModuleCoverage(name=mod_name))

            for cls_el in classes_el:
                if local_tag(cls_el.tag) != "Class":
                    continue
                if cls_el.attrib.get("skippedDueTo"):
                    continue

                cls_name = ""
                methods_el = None
                for cc in cls_el:
                    ctag = local_tag(cc.tag)
                    if ctag == "FullName" and cc.text:
                        cls_name = cc.text.strip()
                    elif ctag == "Methods":
                        methods_el = cc

                if methods_el is None:
                    continue

                for meth_el in methods_el:
                    if local_tag(meth_el.tag) != "Method":
                        continue
                    if meth_el.attrib.get("skippedDueTo"):
                        continue

                    m_name = ""
                    m_file_uid = ""
                    m_comp = _parse_int(meth_el.attrib.get("cyclomaticComplexity"), 0)
                    is_getter = (
                        meth_el.attrib.get("isGetter", "false").strip().lower() == "true"
                    )
                    is_setter = (
                        meth_el.attrib.get("isSetter", "false").strip().lower() == "true"
                    )
                    seq_by_file: dict[str, dict[int, int]] = {}
                    br_by_file: dict[str, list[BranchPoint]] = {}

                    for mchild in meth_el:
                        mctag = local_tag(mchild.tag)
                        if mctag == "Name" and mchild.text:
                            m_name = mchild.text.strip()
                        elif mctag == "FileRef":
                            m_file_uid = mchild.attrib.get("uid", "").strip()
                        elif mctag == "SequencePoints":
                            for sp in mchild:
                                if local_tag(sp.tag) != "SequencePoint":
                                    continue
                                line = _parse_int(sp.attrib.get("sl"), 0)
                                if line < 1:
                                    continue
                                vc = _parse_int(sp.attrib.get("vc"), -1)
                                if vc < 0:
                                    continue
                                fid = sp.attrib.get("fileid", "").strip() or m_file_uid
                                f_lines = seq_by_file.setdefault(fid, {})
                                f_lines[line] = f_lines.get(line, 0) + vc
                        elif mctag == "BranchPoints":
                            for bp in mchild:
                                if local_tag(bp.tag) != "BranchPoint":
                                    continue
                                line = _parse_int(bp.attrib.get("sl"), 0)
                                if line < 1:
                                    continue
                                vc = _parse_int(bp.attrib.get("vc"), -1)
                                if vc < 0:
                                    continue
                                offset = _parse_int(bp.attrib.get("offset"), 0)
                                end_offset = _parse_int(bp.attrib.get("offsetend"), 0)
                                path_idx = _parse_int(bp.attrib.get("path"), 0)
                                ordinal = _parse_int(bp.attrib.get("ordinal"), 0)
                                fid = bp.attrib.get("fileid", "").strip() or m_file_uid
                                br_by_file.setdefault(fid, []).append(
                                    BranchPoint(
                                        line=line,
                                        offset=offset,
                                        path=path_idx,
                                        hits=vc,
                                        end_offset=end_offset,
                                        ordinal=ordinal,
                                    )
                                )

                    file_uids = set(seq_by_file) | set(br_by_file)
                    if not file_uids and m_file_uid:
                        file_uids = {m_file_uid}

                    for fid in file_uids:
                        raw_path = file_map.get(fid, "")
                        norm_path = normalize_coverage_path(
                            raw_path,
                            repo_root=repo_root,
                            known_files=known_files,
                        )
                        if not norm_path:
                            norm_path = raw_path or f"{mod_name}/{cls_name}"

                        f_lines = seq_by_file.get(fid, {})
                        f_branches = br_by_file.get(fid, [])
                        if not f_lines and not f_branches:
                            continue

                        file_cov = module.files.setdefault(
                            norm_path,
                            FileCoverage(path=norm_path, original_path=raw_path),
                        )
                        cls_cov = file_cov.classes.setdefault(
                            cls_name,
                            ClassCoverage(name=cls_name, filename=norm_path),
                        )
                        meth_obj = MethodCoverage(
                            name=m_name,
                            lines=dict(f_lines),
                            branches=list(f_branches),
                            complexity=m_comp,
                            is_auto_property=(is_getter or is_setter)
                            and len(f_lines) <= 1,
                        )
                        if m_name in cls_cov.methods:
                            prev = cls_cov.methods[m_name]
                            for ln, hits in f_lines.items():
                                prev.lines[ln] = prev.lines.get(ln, 0) + hits
                            prev.branches.extend(f_branches)
                        else:
                            cls_cov.methods[m_name] = meth_obj

                        for ln, hits in f_lines.items():
                            cls_cov.lines[ln] = cls_cov.lines.get(ln, 0) + hits
                            file_cov.lines[ln] = file_cov.lines.get(ln, 0) + hits
                        cls_cov.branches.extend(f_branches)
                        file_cov.branches.extend(f_branches)
                        file_cov.methods[f"{cls_name}::{m_name}"] = meth_obj

    return CoverageReport(
        mode="runtime",
        source_format="opencover",
        modules=modules,
        artifacts=(source_name,) if source_name != "<memory>" else (),
    )


def parse_opencover_xml(
    xml_text: str,
    *,
    source_name: str = "<memory>",
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    """Parse an OpenCover XML string into a `CoverageReport`."""
    root = parse_xml_string(xml_text, source=source_name)
    return _parse_opencover_root(
        root,
        source_name=source_name,
        repo_root=repo_root,
        known_files=known_files,
    )


def parse_opencover(
    path: Path | str,
    *,
    repo_root: Path | None = None,
    known_files: set[str] | None = None,
) -> CoverageReport:
    """Parse an OpenCover XML file (UTF-8 or UTF-16) in a single read into a `CoverageReport`."""
    file_path = Path(path)
    root = parse_xml_file(file_path)
    return _parse_opencover_root(
        root,
        source_name=str(file_path),
        repo_root=repo_root,
        known_files=known_files,
    )
