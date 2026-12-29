#!/usr/bin/env python3
"""Build the local reference model files in models/.

Reference files describe radios that do not have a working driver yet.  They
are loaded offline, listed in the local model table, and clearly marked
"driver needed".  They never enable read or write by themselves.
"""

from __future__ import annotations

import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
MODELS = ROOT / "models"

USB_NOTE = (
    "Most programming cables use a CH340 (1a86:7523), PL2303 (067b:2303) or "
    "CP2102 (10c4:ea60) USB serial chip. That identifies the cable chip, not "
    "the radio model, so no USB ID is set for this reference entry."
)
GENERIC_NOTES = (
    "Local reference entry only. Detection lists this model, but read and "
    "write stay disabled until a protocol driver is installed and tested."
)
CHIRP_NOTE = (
    "Ready model. Detection probes this model with its installed CHIRP clone "
    "driver. Read and write use the same CHIRP driver. No internet is used."
)

# Local models that are served by an installed CHIRP clone driver.
# The value is the CHIRP driver name (DRV_TO_RADIO key).
CHIRP_MODELS = {
    "tidradio-td-h8": "TIDRADIO_TD-H8",
    "baofeng-uv-5r": "Baofeng_UV-5R",
    "baofeng-bf-f8hp": "Baofeng_BF-F8HP",
    "baofeng-uv-82": "Baofeng_UV-82",
    "baofeng-bf-888s": "Baofeng_BF-888",
    "radioddity-db25-g": "Radioddity_DB25-G",
    "tyt-th-uv88": "TYT_TH-UV88",
    "kenwood-tk-270g": "Kenwood_TK-270G",
    "anytone-at-778uv": "AnyTone_778UV",
    "anytone-at-778uvii": "AnyTone_778UV_VOX",
}

# Extra TD-H8 variants that share the CHIRP tdh8 driver with different idents.
CHIRP_EXTRA_MODELS = [
    ("tidradio-td-h8-gmrs", "TIDRADIO", "TIDRADIO TD-H8", "GMRS", "TIDRADIO_TD-H8-GMRS"),
    ("tidradio-td-h8-ham", "TIDRADIO", "TIDRADIO TD-H8", "HAM", "TIDRADIO_TD-H8-HAM"),
]

# (id, brand, name, variant, protocol_notes)
REFERENCE_MODELS = [
    # TIDRADIO (TD-H3 is ready in the three separate td-h3 files)
    ("tidradio-td-h8", "TIDRADIO", "TIDRADIO TD-H8", "TD-H8 family",
     "TIDRADIO serial programming protocol for the TD-H8. It is not the TD-H3 protocol and needs its own driver."),
    ("tidradio-td-h9", "TIDRADIO", "TIDRADIO TD-H9", "TD-H9 family",
     "TIDRADIO serial programming protocol for the TD-H9. It is not the TD-H3 protocol and needs its own driver."),

    # Baofeng and similar radios
    ("baofeng-uv-5r", "Baofeng", "Baofeng UV-5R", "UV-5R family (UV-5R Plus, UV-5RTP and similar)",
     "Baofeng two-way serial clone protocol used by the UV-5R family. Uses the installed CHIRP Baofeng_UV-5R driver; firmware variants must be checked."),
    ("baofeng-bf-f8hp", "Baofeng", "Baofeng BF-F8HP", "BF-F8HP family",
     "Baofeng two-way serial clone protocol. Needs a driver and verification of the exact firmware."),
    ("baofeng-uv-82", "Baofeng", "Baofeng UV-82", "UV-82 family",
     "Baofeng two-way serial clone protocol. Needs a driver and verification of the exact model and firmware."),
    ("baofeng-bf-888s", "Baofeng", "Baofeng BF-888S", "BF-888S family",
     "Baofeng BF-888S serial programming protocol. Needs a driver and verification of the exact model and firmware."),

    # Radioddity
    ("radioddity-gd-77", "Radioddity", "Radioddity GD-77", "DMR handheld",
     "Vendor DMR programming protocol and codeplug format. Needs a dedicated driver; not a simple serial clone."),
    ("radioddity-gd-88", "Radioddity", "Radioddity GD-88", "DMR handheld",
     "Vendor DMR CPS/codeplug protocol for the GD-88. Needs a dedicated driver; not a simple serial clone."),
    ("radioddity-rd-5r", "Radioddity", "Radioddity RD-5R", "DMR handheld",
     "Vendor DMR programming protocol and codeplug format. Needs a dedicated driver; not a simple serial clone."),
    ("radioddity-db25-g", "Radioddity", "Radioddity DB25-G", "GMRS mobile",
     "Vendor serial/CPS programming protocol. Needs a dedicated driver and model-specific test."),

    # TYT
    ("tyt-md-380", "TYT", "TYT MD-380", "DMR handheld",
     "Vendor DMR CPS/codeplug protocol. Needs a dedicated driver; not a simple serial clone."),
    ("tyt-md-uv380", "TYT", "TYT MD-UV380", "DMR handheld",
     "Vendor DMR CPS/codeplug protocol. Needs a dedicated driver; not a simple serial clone."),
    ("tyt-th-uv88", "TYT", "TYT TH-UV88", "Analog handheld",
     "TYT serial programming protocol. Needs a dedicated driver and firmware check."),

    # Anytone
    ("anytone-at-d878uv", "Anytone", "Anytone AT-D878UV", "DMR handheld",
     "Vendor DMR CPS/codeplug protocol. Needs a dedicated driver; not a simple serial clone."),
    ("anytone-at-d578uv", "Anytone", "Anytone AT-D578UV", "DMR mobile",
     "Vendor DMR CPS/codeplug protocol. Needs a dedicated driver; not a simple serial clone."),
    ("anytone-at-778uv", "Anytone", "Anytone AT-778UV", "Analog dual-band mobile",
     "AnyTone serial clone protocol. Uses the installed CHIRP AnyTone_778UV driver."),
    ("anytone-at-778uvii", "Anytone", "Anytone AT-778UVII", "Analog dual-band mobile (second generation, VOX)",
     "AnyTone serial clone protocol for the VOX-equipped second generation AT-778UVII. Uses the installed CHIRP AnyTone_778UV_VOX driver."),
    ("anytone-at-779uv", "Anytone", "Anytone AT-779UV", "Analog dual-band mobile",
     "Vendor serial/CPS programming protocol. Needs a dedicated driver and model-specific test."),

    # Stryker
    ("stryker-sr-25mc", "Stryker", "Stryker SR-25MC", "10-meter/CB radio",
     "Vendor CPS programming protocol. Many CB/10-meter radios use a vendor-specific interface; needs a dedicated driver."),
    ("stryker-sr-94hpc", "Stryker", "Stryker SR-94HPC", "10-meter radio (Apollo II platform)",
     "Vendor Windows CPS protocol for the Stryker SR-94HPC (Apollo II platform). Needs a dedicated driver."),
    ("stryker-sr-655hpc", "Stryker", "Stryker SR-655HPC", "10-meter radio",
     "Vendor CPS programming protocol. Needs a dedicated driver and model-specific test."),
    ("stryker-sr-955hpc", "Stryker", "Stryker SR-955HPC", "10-meter radio",
     "Vendor CPS programming protocol. Needs a dedicated driver and model-specific test."),

    # Motorola
    ("motorola-gp340", "Motorola", "Motorola GP340", "Analog handheld",
     "Motorola CPS/proprietary programming protocol. Needs a dedicated driver; not a simple serial clone."),
    ("motorola-cp200", "Motorola", "Motorola CP200", "Analog handheld",
     "Motorola CPS/proprietary programming protocol. Needs a dedicated driver; not a simple serial clone."),
    ("motorola-ht750", "Motorola", "Motorola HT750", "Analog handheld",
     "Motorola CPS/proprietary programming protocol. Needs a dedicated driver; not a simple serial clone."),
    ("motorola-xpr-6550", "Motorola", "Motorola XPR 6550", "MOTOTRBO DMR handheld",
     "Motorola MOTOTRBO DMR CPS/codeplug protocol. Needs a dedicated driver; not a simple serial clone."),

    # Kenwood
    ("kenwood-tk-270g", "Kenwood", "Kenwood TK-270G", "Analog handheld",
     "Kenwood CPS/proprietary programming protocol. Needs a dedicated driver; not a simple serial clone."),
    ("kenwood-tk-880", "Kenwood", "Kenwood TK-880", "Analog mobile",
     "Kenwood CPS/proprietary programming protocol. Needs a dedicated driver; not a simple serial clone."),
    ("kenwood-tm-v71a", "Kenwood", "Kenwood TM-V71A", "Analog dual-band mobile",
     "Kenwood CPS/programming protocol. Needs a dedicated driver; not a simple serial clone."),
    ("kenwood-nx-1300", "Kenwood", "Kenwood NX-1300", "NEXEDGE handheld",
     "Kenwood NEXEDGE CPS/programming protocol. Needs a dedicated driver; not a simple serial clone."),
]

CHIRP = "https://chirpmyradio.com/projects/chirp/wiki/Supported_Radios"
DMRCONFIG = "https://github.com/OpenRTX/dmrconfig"
QDMR = "https://github.com/hmatuschek/qdmr"


def src(project, url, file="", license="", note=""):
    return {"project": project, "url": url, "file": file, "license": license, "note": note}


# Public stock-protocol research. "open_source_available" means a known open-source
# project has a driver for the stock firmware, but it is not integrated here yet.
# "no_public_driver_found" means no public open-source stock driver was verified.
DRIVER_RESEARCH = {
    "tidradio-td-h8": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", CHIRP, "chirp/drivers/tdh8.py", "GPL-3.0",
                               "CHIRP lists TD-H8, TD-H8-GMRS and TD-H8-HAM; shared H8/H3 driver.")],
    },
    "tidradio-td-h9": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "CHIRP feature request #12216 is open; no stock driver found.",
    },
    "baofeng-uv-5r": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", "https://github.com/kk7ds/chirp/blob/master/chirp/drivers/uv5r.py",
                                "chirp/drivers/uv5r.py", "GPL-3.0", "Clone-mode EEPROM driver at 9600 baud.")],
    },
    "baofeng-bf-f8hp": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", CHIRP, "", "GPL-3.0", "Listed separately; do not assume UV-5R images are interchangeable.")],
    },
    "baofeng-uv-82": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", CHIRP, "", "GPL-3.0")],
    },
    "baofeng-bf-888s": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", CHIRP, "", "GPL-3.0", "CHIRP lists the BF-888 family; BF-888S variants must be checked.")],
    },
    "radioddity-gd-77": {
        "driver_status": "open_source_available",
        "driver_sources": [src("dmrconfig", DMRCONFIG, "gd77.c", "BSD-3-Clause"), src("qdmr", QDMR, "", "GPL-3.0")],
    },
    "radioddity-gd-88": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "CPEditor supports the GD-88 but its source is not public; RadioFoundry is a firmware replacement, not a stock driver.",
    },
    "radioddity-rd-5r": {
        "driver_status": "open_source_available",
        "driver_sources": [src("dmrconfig", DMRCONFIG, "rd5r.c", "BSD-3-Clause"), src("qdmr", QDMR, "", "GPL-3.0")],
    },
    "radioddity-db25-g": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", "https://chirpmyradio.com/projects/chirp/wiki/Home", "", "GPL-3.0", "CHIRP lists DB25-G (different from DB20-G).")],
    },
    "tyt-md-380": {
        "driver_status": "open_source_available",
        "driver_sources": [src("dmrconfig", DMRCONFIG, "md380.c", "BSD-3-Clause"), src("qdmr", QDMR, "", "GPL-3.0")],
    },
    "tyt-md-uv380": {
        "driver_status": "open_source_available",
        "driver_sources": [src("dmrconfig", DMRCONFIG, "uv380.c", "BSD-3-Clause"), src("qdmr", QDMR, "", "GPL-3.0")],
    },
    "tyt-th-uv88": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", CHIRP, "", "GPL-3.0")],
    },
    "anytone-at-d878uv": {
        "driver_status": "open_source_available",
        "driver_sources": [src("dmrconfig", DMRCONFIG, "anytone_ht.c", "BSD-3-Clause"), src("qdmr", QDMR, "", "GPL-3.0")],
    },
    "anytone-at-d578uv": {
        "driver_status": "open_source_available",
        "driver_sources": [src("qdmr", QDMR, "", "GPL-3.0", "qdmr lists AT-D578UV and AT-D578UV II.")],
    },
    "anytone-at-779uv": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", CHIRP, "", "GPL-3.0", "CHIRP lists 779UV.")],
    },
    "stryker-sr-25mc": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "No public stock protocol driver found; vendor CPS may be required.",
    },
    "stryker-sr-94hpc": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "Stryker provides only a Windows CPS (SR_94_Setup_1.00.exe); its main board is the Apollo II platform (APOLLOIIPCB1).",
    },
    "stryker-sr-655hpc": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "No public stock protocol driver found; vendor CPS may be required.",
    },
    "stryker-sr-955hpc": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "No public stock protocol driver found; vendor CPS may be required.",
    },
    "motorola-gp340": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "Vendor CPS (ENLN4115 family) exists; no public open-source stock driver verified.",
    },
    "motorola-cp200": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "Vendor CP/CM-series CPS exists; no public open-source stock driver verified.",
    },
    "motorola-ht750": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "Vendor HTPro-series CPS exists; no public open-source stock driver verified.",
    },
    "motorola-xpr-6550": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "Vendor MOTOTRBO CPS exists; no public open-source stock driver verified.",
    },
    "kenwood-tk-270g": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", CHIRP, "", "GPL-3.0")],
    },
    "kenwood-tk-880": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", CHIRP, "", "GPL-3.0")],
    },
    "kenwood-tm-v71a": {
        "driver_status": "open_source_available",
        "driver_sources": [src("CHIRP", CHIRP, "", "GPL-3.0", "CHIRP lists TM-V71; the A suffix is not confirmed.")],
    },
    "kenwood-nx-1300": {
        "driver_status": "no_public_driver_found",
        "driver_sources": [],
        "driver_note": "CHIRP lists NX-800 but not NX-1300; vendor KPG software may be required.",
    },
}


def chirp_document(model_id, brand, name, variant, protocol_notes, chirp_driver):
    return {
        "format": "radio-active-model",
        "version": 1,
        "id": model_id,
        "brand": brand,
        "name": name,
        "variant": variant,
        "status": "ready",
        "driver": "chirp",
        "chirp_driver": chirp_driver,
        "match": {
            "ident_hex": "",
            "usb_vid": "",
            "usb_pid": "",
            "usb_note": USB_NOTE,
        },
        "memory": None,
        "protocol_notes": protocol_notes,
        "driver_status": "integrated",
        "driver_sources": [
            {
                "project": "CHIRP",
                "url": "https://chirpmyradio.com/projects/chirp/wiki/Supported_Radios",
                "file": f"{chirp_driver} (installed CHIRP package)",
                "license": "GPL-3.0",
                "note": "Loaded locally from the installed CHIRP package.",
            }
        ],
        "driver_note": "",
        "notes": CHIRP_NOTE,
    }


def build() -> None:
    MODELS.mkdir(parents=True, exist_ok=True)
    ready = 0
    reference = 0
    for model_id, brand, name, variant, protocol_notes in REFERENCE_MODELS:
        chirp_driver = CHIRP_MODELS.get(model_id)
        if chirp_driver:
            if model_id == "tidradio-td-h8":
                variant = "Unlocked"
            doc = chirp_document(model_id, brand, name, variant, protocol_notes, chirp_driver)
            ready += 1
        else:
            research = DRIVER_RESEARCH[model_id]
            doc = {
                "format": "radio-active-model",
                "version": 1,
                "id": model_id,
                "brand": brand,
                "name": name,
                "variant": variant,
                "status": "reference",
                "driver": "reference",
                "match": {
                    "ident_hex": "",
                    "usb_vid": "",
                    "usb_pid": "",
                    "usb_note": USB_NOTE,
                },
                "memory": None,
                "protocol_notes": protocol_notes,
                "driver_status": research["driver_status"],
                "driver_sources": research.get("driver_sources", []),
                "driver_note": research.get("driver_note", ""),
                "notes": GENERIC_NOTES,
            }
            reference += 1
        path = MODELS / f"{model_id}.json"
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    for model_id, brand, name, variant, chirp_driver in CHIRP_EXTRA_MODELS:
        doc = chirp_document(
            model_id, brand, name, variant,
            f"TIDRADIO TD-H8 {variant} variant. Uses the installed CHIRP tdh8 clone driver.",
            chirp_driver,
        )
        path = MODELS / f"{model_id}.json"
        path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        ready += 1
    print(f"Wrote {ready} CHIRP-ready model files and {reference} reference model files to {MODELS}")


if __name__ == "__main__":
    build()
