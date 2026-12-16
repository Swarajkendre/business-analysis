"""Vectorised Pandas cleaning for data.gov.in MSME unit records.

The API returns every field as a string; district names arrive in mixed
case ("mumbai", "MUMBAI", "Mumbai Suburban"), dates in several formats,
and numerics with commas/rupee symbols. This module normalises all of it.
"""
from __future__ import annotations

import re
from typing import Iterable, Mapping

import pandas as pd

# Canonical column order matching sql/schema.sql `units`
UNITS_COLUMNS = [
    "udyam_reg_no", "unit_name", "enterprise_type", "nic_code", "sector",
    "district", "taluka", "town_village", "pincode", "state",
    "date_of_registration", "original_reg_date",
    "employees_male", "employees_female", "employees_total",
    "turnover_in_rs", "investment_in_rs",
    "latitude", "longitude", "source_updated_at",
]

# Map possible API field names -> canonical columns (lower-cased match)
FIELD_ALIASES = {
    "udyam_reg_no": ["udyam_reg_no", "udyam registration no", "registration_number",
                     "udhyam_reg_no", "msme_reg_no", "reg_no"],
    "unit_name": ["name_of_the_unit", "unit_name", "establishment_name",
                  "name_of_establishment", "firm_name"],
    "enterprise_type": ["type_of_enterprise", "enterprise_type", "class_of_enterprise"],
    "nic_code": ["nic_code", "industry_class", "division", "group"],
    "district": ["district", "district_name", "tahsil_district"],
    "taluka": ["tahsil", "taluka", "tehsil"],
    "town_village": ["town_village", "town/village", "location", "village_town"],
    "pincode": ["pincode", "pin_code"],
    "state": ["state", "state_name"],
    "date_of_registration": ["date_of_registration", "registration_date", "date_of_commencement"],
    "original_reg_date": ["original_with_dedb_msmes_stategovt_registration_no_date"],
    "employees_male": ["no_of_male_employees", "male_employees"],
    "employees_female": ["no_of_female_employees", "female_employees"],
    "employees_total": ["total_no_of_employees", "total_employees"],
    "turnover_in_rs": ["total_turnover_in_rs", "turnover_in_rs", "annual_turnover"],
    "investment_in_rs": ["investment_in_p_and_m_or_e_in_rs", "investment_in_rs",
                         "value_of_plant_machinery"],
    "latitude": ["latitude", "lat"],
    "longitude": ["longitude", "lng", "lon"],
    "source_updated_at": ["lastupdate", "updated_at", "timestamp"],
}

DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d-%b-%Y", "%Y/%m/%d")

_MAHARASHTRA_DISTRICTS = {
    "ahmednagar": "Ahmednagar", "akola": "Akola", "amravati": "Amravati",
    "aurangabad": "Chhatrapati Sambhajinagar", "beed": "Beed",
    "bhandara": "Bhandara", "buldhana": "Buldhana", "chandrapur": "Chandrapur",
    "dhule": "Dhule", "gadchiroli": "Gadchiroli", "gondia": "Gondia",
    "hingoli": "Hingoli", "jalgaon": "Jalgaon", "jalna": "Jalna",
    "kolhapur": "Kolhapur", "latur": "Latur", "mumbai": "Mumbai City",
    "mumbai city": "Mumbai City", "mumbai suburban": "Mumbai Suburban",
    "thane": "Thane", "navi mumbai": "Mumbai Suburban",
    "nagpur": "Nagpur", "nanded": "Nanded", "nandurbar": "Nandurbar",
    "nasik": "Nashik", "nashik": "Nashik", "osmanabad": "Osmanabad",
    "palghar": "Palghar", "parbhani": "Parbhani", "puner": "Pune",
    "pune": "Pune", "raigad": "Raigad", "ratnagiri": "Ratnagiri",
    "sangli": "Sangli", "satara": "Satara", "sindhudurg": "Sindhudurg",
    "solapur": "Solapur", "sonepur": "Sonipat", "wardha": "Wardha",
    "washim": "Washim", "yavatmal": "Yavatmal", "gardena": "Mumbai Suburban",
}


def _norm_text(x) -> str:
    if pd.isna(x):
        return ""
    return re.sub(r"\s+", " ", str(x)).strip()


def normalise_district(name: str) -> str:
    key = _norm_text(name).lower()
    if not key:
        return ""
    if key in _MAHARASHTRA_DISTRICTS:
        return _MAHARASHTRA_DISTRICTS[key]
    # Title-case fallback so "PUNE " and "Pune" collapse together
    return _norm_text(name).title()


def parse_money(x) -> float | None:
    """'₹ 1,25,000.50' / '125000' / '' -> float | None (never negative)."""
    s = _norm_text(x)
    if not s or s.lower() in {"na", "n.a.", "nil", "none"}:
        return None
    s = re.sub(r"[₹Rs.,\s-]", "", s, flags=re.I)
    if not s.isdigit():
        return None
    val = float(s)
    return val if val >= 0 else None


def parse_int(x) -> int | None:
    v = parse_money(x)
    return int(v) if v is not None else None


def parse_date(x) -> object | None:
    s = _norm_text(x)
    if not s:
        return None
    for fmt in DATE_FORMATS:
        try:
            return pd.Timestamp.strptime(s, fmt).date()
        except ValueError:
            continue
    ts = pd.to_datetime(s, errors="coerce", dayfirst=True)
    return None if pd.isna(ts) else ts.date()


def derive_sector(nic_code: str, raw: str = "") -> str:
    """NIC division < 34 => Manufacturing, else Services (Udyam convention)."""
    hint = (_norm_text(raw) or "").lower()
    if "manufactur" in hint:
        return "Manufacturing"
    if "service" in hint:
        return "Services"
    digits = re.sub(r"\D", "", _norm_text(nic_code))
    if digits:
        try:
            return "Manufacturing" if int(digits[:2]) < 34 else "Services"
        except ValueError:
            pass
    return "Unknown"


def _resolve_columns(records: Iterable[Mapping]) -> dict[str, str]:
    keys = {k.lower().strip(): k for r in records for k in r}
    mapping: dict[str, str] = {}
    for canon, aliases in FIELD_ALIASES.items():
        for a in aliases:
            if a in keys:
                mapping[canon] = keys[a]
                break
    return mapping


def clean_units(records: Iterable[Mapping]) -> pd.DataFrame:
    """Raw API records -> tidy DataFrame ready for COPY into `units`."""
    recs = list(records)
    if not recs:
        return pd.DataFrame(columns=UNITS_COLUMNS)

    cols = _resolve_columns(recs)
    df = pd.json_normalize(recs)

    out = pd.DataFrame(index=df.index)
    for canon in UNITS_COLUMNS:
        src = cols.get(canon)
        out[canon] = df[src].map(_norm_text) if src else ""

    # --- text fields ----------------------------------------------------
    out["unit_name"] = out["unit_name"].str.title().replace("", pd.NA)
    out["enterprise_type"] = (
        out["enterprise_type"].str.strip().str.capitalize()
        .replace({"Micro ": "Micro", "Medium ": "Medium"})
    )
    out["district"] = out["district"].map(normalise_district).replace("", pd.NA)
    out["state"] = out["state"].map(normalise_district)
    out.loc[out["state"].isna(), "state"] = "Maharashtra"
    out["pincode"] = (
        out["pincode"].astype(str).str.extract(r"(\d{6})")[0]
    )

    # --- sector from NIC or free-text ----------------------------------
    raw_sector = df[cols["enterprise_type"]] if "enterprise_type" in cols else ""
    out["sector"] = [derive_sector(n, s) for n, s in zip(out["nic_code"], raw_sector)]

    # --- numerics --------------------------------------------------------
    for c in ("employees_male", "employees_female"):
        out[c] = out[c].map(parse_int)
    out["employees_total"] = out["employees_total"].map(parse_int)
    mask = out["employees_total"].isna()
    out.loc[mask, "employees_total"] = (
        out.loc[mask, "employees_male"].fillna(0)
        + out.loc[mask, "employees_female"].fillna(0)
    ).replace(0, pd.NA)
    for c in ("turnover_in_rs", "investment_in_rs"):
        out[c] = out[c].map(parse_money)
    for c in ("latitude", "longitude"):
        out[c] = pd.to_numeric(out[c], errors="coerce").clip(-90, 90)

    # --- dates ------------------------------------------------------------
    for c in ("date_of_registration", "original_reg_date"):
        out[c] = out[c].map(parse_date)
    out["source_updated_at"] = out["source_updated_at"].map(parse_date)

    # --- keys & dedupe ------------------------------------------------------
    out["udyam_reg_no"] = (
        out["udyam_reg_no"].astype(str).str.upper().str.extract(r"([A-Z0-9-]{8,})")[0]
    )
    out = out.dropna(subset=["udyam_reg_no"])
    out = out.drop_duplicates(subset="udyam_reg_no", keep="last")
    return out[UNITS_COLUMNS].reset_index(drop=True)
