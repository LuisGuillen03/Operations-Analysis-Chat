from __future__ import annotations

from pathlib import Path
from zipfile import ZipFile
import xml.etree.ElementTree as ET

import pandas as pd


MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS = {"main": MAIN_NS, "rel": REL_NS}


def _column_to_index(cell_reference: str) -> int:
    letters = []
    for character in cell_reference:
        if character.isalpha():
            letters.append(character.upper())
        else:
            break

    index = 0
    for character in letters:
        index = index * 26 + (ord(character) - 64)
    return index - 1


def _load_shared_strings(zip_file: ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zip_file.namelist():
        return []

    shared_root = ET.fromstring(zip_file.read("xl/sharedStrings.xml"))
    strings: list[str] = []
    for string_item in shared_root.findall("main:si", NS):
        parts = [node.text or "" for node in string_item.iterfind(".//main:t", NS)]
        strings.append("".join(parts))
    return strings


def _load_sheet_targets(zip_file: ZipFile) -> list[tuple[str, str]]:
    workbook_root = ET.fromstring(zip_file.read("xl/workbook.xml"))
    rels_root = ET.fromstring(zip_file.read("xl/_rels/workbook.xml.rels"))
    rel_map = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels_root}

    sheet_targets: list[tuple[str, str]] = []
    sheets_node = workbook_root.find("main:sheets", NS)
    if sheets_node is None:
        return sheet_targets

    for sheet in sheets_node:
        name = sheet.attrib["name"]
        relation_id = sheet.attrib[f"{{{REL_NS}}}id"]
        target = rel_map[relation_id]
        sheet_path = target if target.startswith("xl/") else f"xl/{target}"
        sheet_targets.append((name, sheet_path))
    return sheet_targets


def _extract_cell_value(cell: ET.Element, shared_strings: list[str]) -> str:
    cell_type = cell.attrib.get("t")
    value_node = cell.find("main:v", NS)
    raw_value = "" if value_node is None or value_node.text is None else value_node.text

    if cell_type == "s" and raw_value != "":
        return shared_strings[int(raw_value)]
    if cell_type == "inlineStr":
        inline_node = cell.find("main:is", NS)
        if inline_node is None:
            return ""
        return "".join(part.text or "" for part in inline_node.iterfind(".//main:t", NS))
    return raw_value


def _sheet_to_dataframe(zip_file: ZipFile, sheet_path: str, shared_strings: list[str]) -> pd.DataFrame:
    root = ET.fromstring(zip_file.read(sheet_path))
    rows_node = root.findall(".//main:sheetData/main:row", NS)
    parsed_rows: list[list[str]] = []

    for row in rows_node:
        cell_map: dict[int, str] = {}
        max_index = -1
        for cell in row.findall("main:c", NS):
            reference = cell.attrib.get("r", "")
            column_index = _column_to_index(reference)
            cell_map[column_index] = _extract_cell_value(cell, shared_strings)
            max_index = max(max_index, column_index)

        values = ["" for _ in range(max_index + 1)]
        for index, value in cell_map.items():
            values[index] = value
        parsed_rows.append(values)

    if not parsed_rows:
        return pd.DataFrame()

    max_width = max(len(row) for row in parsed_rows)
    padded_rows = [row + [""] * (max_width - len(row)) for row in parsed_rows]
    header_row = padded_rows[0]

    seen_headers: dict[str, int] = {}
    headers: list[str] = []
    for index, header in enumerate(header_row):
        normalized = header.strip() or f"column_{index + 1}"
        if normalized in seen_headers:
            seen_headers[normalized] += 1
            normalized = f"{normalized}_{seen_headers[normalized]}"
        else:
            seen_headers[normalized] = 1
        headers.append(normalized)

    records = [dict(zip(headers, row[: len(headers)])) for row in padded_rows[1:]]
    return pd.DataFrame(records, columns=headers)


def read_workbook(xlsx_path: str | Path) -> dict[str, pd.DataFrame]:
    workbook_path = Path(xlsx_path)
    workbook: dict[str, pd.DataFrame] = {}

    with ZipFile(workbook_path) as zip_file:
        shared_strings = _load_shared_strings(zip_file)
        for sheet_name, sheet_path in _load_sheet_targets(zip_file):
            workbook[sheet_name] = _sheet_to_dataframe(zip_file, sheet_path, shared_strings)

    return workbook
