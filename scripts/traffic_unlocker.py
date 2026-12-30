#!/usr/bin/env python3
"""Semantic traffic-car/unlock patcher for NFS HP2 PS2 NTSC-U.

The patch data was reconstructed from the public playable-traffic-cars XDELTA.
It patches both GLOBALB.BUN and GLOBALB.LZC for roster/frontend/camera behavior,
and SLUS_203.62 for the executable-side changes from the source XDELTA. The public
XDELTA only changed the BUN and executable, but HP2 PS2 testing shows the compressed
LZC is the authoritative copy for several runtime systems. Dual-database patching is
therefore used as a compatibility measure while preserving the exact record layout.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence, Tuple

from ea_comp_lzc import build_lzc_bytes, decompress_lzc_bytes, parse_lzc_header
# Some source exports omit the two optional registry modules (SLUS_* ignore rule).
from importlib.util import find_spec

HAS_SLUS_CATALOG = all(find_spec(name) is not None for name in ("slus_game_patches", "slus_research_catalog"))
if HAS_SLUS_CATALOG:
    from slus_game_patches import (
        PATCH_GROUPS as SLUS_GAME_PATCH_GROUPS,
        PATCH_ORDER as SLUS_GAME_PATCH_ORDER,
        PATCH_VARIANT_FAMILIES as SLUS_GAME_PATCH_VARIANT_FAMILIES,
        analyze_all_groups as analyze_slus_game_groups,
        resolve_dependencies as resolve_slus_game_dependencies,
        sync_slus_patches,
    )
    from slus_research_catalog import (
        DEVELOPER_TOOLS as SLUS_DEVELOPER_TOOLS,
        HIDDEN_EASTER_EGGS as SLUS_HIDDEN_EASTER_EGGS,
        TRACK_REPLAY_TOOLS as SLUS_TRACK_REPLAY_TOOLS,
        SlusResearchFeature,
    )
else:
    SLUS_GAME_PATCH_ORDER = ()
    SLUS_GAME_PATCH_VARIANT_FAMILIES = {}

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
except Exception:  # pragma: no cover
    tk = None
    messagebox = None
    ttk = None

RECORD_SIZE = 0x560
GEOM_PATH_RE = re.compile(rb"CARS[\\/][A-Za-z0-9_]+[\\/]GEOMETRY\.BIN", re.I)
CLEAN_GLOBALB_SHA256 = "38ea2b155270ecfd3293615523d09fa68a75196223ce48920b0a1b6b726a9a8a"
CLEAN_SLUS_SHA256 = "7335b8ed479481082c648958f4b5be4da65b74d042d0ab2f5237df801eafacc2"

PATCH_GROUP_DATA = {'traffic_core': [('4DR_SEDAN', 816, '00000000000000', '4e657745437472'),
                  ('4DR_SEDAN', 854, '000000', '437472'),
                  ('4DR_SEDAN', 1248, '00000000', '00c0da45'),
                  ('4DR_SEDAN', 1340, '03', '00'),
                  ('4DR_SEDAN02', 816, '00000000000000', '4e657745437472'),
                  ('4DR_SEDAN02', 854, '000000', '437472'),
                  ('4DR_SEDAN02', 1248, '00000000', '00c0da45'),
                  ('4DR_SEDAN02', 1340, '03', '00'),
                  ('AMBULANCE', 816, '00000000000000', '4e657745437472'),
                  ('AMBULANCE', 854, '000000', '437472'),
                  ('AMBULANCE', 1248, '00000000', '00c0da45'),
                  ('AMBULANCE', 1340, '03', '00'),
                  ('BUS', 816, '00000000000000', '4e657745437472'),
                  ('BUS', 854, '000000', '437472'),
                  ('BUS', 1248, '00000000', '00c0da45'),
                  ('BUS', 1340, '03', '00'),
                  ('COUPE', 816, '00000000000000', '4e657745437472'),
                  ('COUPE', 854, '000000', '437472'),
                  ('COUPE', 1248, '00000000', '00c0da45'),
                  ('COUPE', 1340, '03', '00'),
                  ('FIRETRUCK', 816, '00000000000000', '4e657745437472'),
                  ('FIRETRUCK', 854, '000000', '437472'),
                  ('FIRETRUCK', 1248, '00000000', '00c0da45'),
                  ('FIRETRUCK', 1340, '03', '00'),
                  ('HATCHBACK', 816, '00000000000000', '4e657745437472'),
                  ('HATCHBACK', 854, '000000', '437472'),
                  ('HATCHBACK', 1248, '00000000', '00c0da45'),
                  ('HATCHBACK', 1340, '03', '00'),
                  ('HATCHBACK02', 816, '00000000000000', '4e657745437472'),
                  ('HATCHBACK02', 854, '000000', '437472'),
                  ('HATCHBACK02', 1248, '00000000', '00c0da45'),
                  ('HATCHBACK02', 1340, '03', '00'),
                  ('MINIVAN', 816, '00000000000000', '4e657745437472'),
                  ('MINIVAN', 854, '000000', '437472'),
                  ('MINIVAN', 1248, '00000000', '00c0da45'),
                  ('MINIVAN', 1340, '03', '00'),
                  ('PANELVAN', 816, '00000000000000', '4e657745437472'),
                  ('PANELVAN', 854, '000000', '437472'),
                  ('PANELVAN', 1248, '00000000', '00c0da45'),
                  ('PANELVAN', 1340, '03', '00'),
                  ('PARCELVAN', 816, '00000000000000', '4e657745437472'),
                  ('PARCELVAN', 854, '000000', '437472'),
                  ('PARCELVAN', 1248, '00000000', '00c0da45'),
                  ('PARCELVAN', 1340, '03', '00'),
                  ('PICKUP', 816, '00000000000000', '4e657745437472'),
                  ('PICKUP', 854, '000000', '437472'),
                  ('PICKUP', 1248, '00000000', '00c0da45'),
                  ('PICKUP', 1340, '03', '00'),
                  ('SUV', 816, '00000000000000', '4e657745437472'),
                  ('SUV', 854, '000000', '437472'),
                  ('SUV', 1248, '00000000', '00c0da45'),
                  ('SUV', 1340, '03', '00'),
                  ('TAXI', 816, '00000000000000', '4e657745437472'),
                  ('TAXI', 854, '000000', '437472'),
                  ('TAXI', 1248, '00000000', '00c0da45'),
                  ('TAXI', 1340, '03', '00'),
                  ('TAXI02', 816, '00000000000000', '4e657745437472'),
                  ('TAXI02', 854, '000000', '437472'),
                  ('TAXI02', 1248, '00000000', '00c0da45'),
                  ('TAXI02', 1340, '03', '00')],
 'large_vehicle_cameras': [('AMBULANCE', 960, '00', '03'),
                           ('AMBULANCE', 964, '00', '03'),
                           ('AMBULANCE', 980, '00000000', 'c74b37bf'),
                           ('AMBULANCE', 986, '0000', 'c03f'),
                           ('AMBULANCE', 992, '0000', 'c2fa'),
                           ('AMBULANCE', 1008, '00', '02'),
                           ('AMBULANCE', 1014, '0000', '2041'),
                           ('AMBULANCE', 1018, '0000', '8040'),
                           ('AMBULANCE', 1024, '00000000', '9b05c623'),
                           ('AMBULANCE', 1040, '00', '02'),
                           ('AMBULANCE', 1046, '000000000000', '084166665640'),
                           ('AMBULANCE', 1056, '00000000', '7805c623'),
                           ('AMBULANCE', 1108, '00000000', 'c74b37bf'),
                           ('AMBULANCE', 1114, '0000', 'c03f'),
                           ('AMBULANCE', 1120, '0000', 'c2fa'),
                           ('AMBULANCE', 1136, '00', '02'),
                           ('AMBULANCE', 1142, '0000', '2041'),
                           ('AMBULANCE', 1146, '0000', '8040'),
                           ('AMBULANCE', 1152, '00000000', '9b05c623'),
                           ('AMBULANCE', 1168, '00', '02'),
                           ('AMBULANCE', 1174, '000000000000', '084166665640'),
                           ('AMBULANCE', 1184, '00000000', '7805c623'),
                           ('BUS', 1012, 'dd2434', '9a9981'),
                           ('BUS', 1046, '1c', '6c'),
                           ('BUS', 1140, 'dd2434', '9a9981'),
                           ('BUS', 1174, '1c', '6c'),
                           ('FIRETRUCK', 960, '00', '03'),
                           ('FIRETRUCK', 964, '00', '03'),
                           ('FIRETRUCK', 980, '0000000000000000', '79e9b6c0f6281c40'),
                           ('FIRETRUCK', 992, '0000', 'c2fa'),
                           ('FIRETRUCK', 1008, '00', '02'),
                           ('FIRETRUCK', 1014, '000000000000', '60413333ab40'),
                           ('FIRETRUCK', 1024, '00000000', '9b05c623'),
                           ('FIRETRUCK', 1040, '00', '02'),
                           ('FIRETRUCK', 1046, '000000000000', '4841cdcc9440'),
                           ('FIRETRUCK', 1056, '00000000', '7805c623'),
                           ('FIRETRUCK', 1108, '0000000000000000', '79e9b6c0f6281c40'),
                           ('FIRETRUCK', 1120, '0000', 'c2fa'),
                           ('FIRETRUCK', 1136, '00', '02'),
                           ('FIRETRUCK', 1142, '000000000000', '60413333ab40'),
                           ('FIRETRUCK', 1152, '00000000', '9b05c623'),
                           ('FIRETRUCK', 1168, '00', '02'),
                           ('FIRETRUCK', 1174, '000000000000', '4841cdcc9440'),
                           ('FIRETRUCK', 1184, '00000000', '7805c623'),
                           ('MINIVAN', 960, '00', '03'),
                           ('MINIVAN', 964, '00', '03'),
                           ('MINIVAN', 980, '00000000', 'c74b37bf'),
                           ('MINIVAN', 986, '0000', '803f'),
                           ('MINIVAN', 992, '0000', '7805'),
                           ('MINIVAN', 1008, '00', '02'),
                           ('MINIVAN', 1012, '0000000000000000', '9a99e94033331340'),
                           ('MINIVAN', 1024, '00000000', '5802c623'),
                           ('MINIVAN', 1040, '00', '02'),
                           ('MINIVAN', 1044, '0000000000000000', '6666c64033331340'),
                           ('MINIVAN', 1056, '00000000', '2003c623'),
                           ('MINIVAN', 1108, '00000000', 'c74b37bf'),
                           ('MINIVAN', 1114, '0000', '803f'),
                           ('MINIVAN', 1120, '0000', '7805'),
                           ('MINIVAN', 1136, '00', '02'),
                           ('MINIVAN', 1140, '0000000000000000', '9a99e94033331340'),
                           ('MINIVAN', 1152, '00000000', '5802c623'),
                           ('MINIVAN', 1168, '00', '02'),
                           ('MINIVAN', 1172, '0000000000000000', '6666c64033331340'),
                           ('MINIVAN', 1184, '00000000', '2003c623'),
                           ('PANELVAN', 960, '00', '03'),
                           ('PANELVAN', 964, '00', '03'),
                           ('PANELVAN', 980, '00000000', 'c74b37bf'),
                           ('PANELVAN', 986, '0000', '803f'),
                           ('PANELVAN', 992, '0000', '7805'),
                           ('PANELVAN', 1008, '00', '02'),
                           ('PANELVAN', 1012, '0000000000000000', '9a99e94033331340'),
                           ('PANELVAN', 1024, '00000000', '5802c623'),
                           ('PANELVAN', 1040, '00', '02'),
                           ('PANELVAN', 1044, '0000000000000000', '6666c64033331340'),
                           ('PANELVAN', 1056, '00000000', '2003c623'),
                           ('PANELVAN', 1108, '00000000', 'c74b37bf'),
                           ('PANELVAN', 1114, '0000', '803f'),
                           ('PANELVAN', 1120, '0000', '7805'),
                           ('PANELVAN', 1136, '00', '02'),
                           ('PANELVAN', 1140, '0000000000000000', '9a99e94033331340'),
                           ('PANELVAN', 1152, '00000000', '5802c623'),
                           ('PANELVAN', 1168, '00', '02'),
                           ('PANELVAN', 1172, '0000000000000000', '6666c64033331340'),
                           ('PANELVAN', 1184, '00000000', '2003c623'),
                           ('PARCELVAN', 960, '00', '03'),
                           ('PARCELVAN', 964, '00', '03'),
                           ('PARCELVAN', 980, '00000000', 'c74b37bf'),
                           ('PARCELVAN', 986, '0000', 'c03f'),
                           ('PARCELVAN', 992, '0000', 'c2fa'),
                           ('PARCELVAN', 1008, '00', '02'),
                           ('PARCELVAN', 1014, '0000', '2041'),
                           ('PARCELVAN', 1018, '0000', '8040'),
                           ('PARCELVAN', 1024, '00000000', '9b05c623'),
                           ('PARCELVAN', 1040, '00', '02'),
                           ('PARCELVAN', 1046, '000000000000', '084166665640'),
                           ('PARCELVAN', 1056, '00000000', '7805c623'),
                           ('PARCELVAN', 1108, '00000000', 'c74b37bf'),
                           ('PARCELVAN', 1114, '0000', 'c03f'),
                           ('PARCELVAN', 1120, '0000', 'c2fa'),
                           ('PARCELVAN', 1136, '00', '02'),
                           ('PARCELVAN', 1142, '0000', '2041'),
                           ('PARCELVAN', 1146, '0000', '8040'),
                           ('PARCELVAN', 1152, '00000000', '9b05c623'),
                           ('PARCELVAN', 1168, '00', '02'),
                           ('PARCELVAN', 1174, '000000000000', '084166665640'),
                           ('PARCELVAN', 1184, '00000000', '7805c623'),
                           ('SUV', 960, '00', '03'),
                           ('SUV', 964, '00', '03'),
                           ('SUV', 980, '00000000', 'c74b37bf'),
                           ('SUV', 986, '0000', '803f'),
                           ('SUV', 992, '0000', '7805'),
                           ('SUV', 1008, '00', '02'),
                           ('SUV', 1012, '0000000000000000', '9a99e94033331340'),
                           ('SUV', 1024, '00000000', '5802c623'),
                           ('SUV', 1040, '00', '02'),
                           ('SUV', 1044, '0000000000000000', '6666c64033331340'),
                           ('SUV', 1056, '00000000', '2003c623'),
                           ('SUV', 1108, '00000000', 'c74b37bf'),
                           ('SUV', 1114, '0000', '803f'),
                           ('SUV', 1120, '0000', '7805'),
                           ('SUV', 1136, '00', '02'),
                           ('SUV', 1140, '0000000000000000', '9a99e94033331340'),
                           ('SUV', 1152, '00000000', '5802c623'),
                           ('SUV', 1168, '00', '02'),
                           ('SUV', 1172, '0000000000000000', '6666c64033331340'),
                           ('SUV', 1184, '00000000', '2003c623')],
 'bus_handling': [('BUS', 280, '0000c03f', '9a99993e'), ('BUS', 770, 'c0', '80'), ('BUS', 780, '000000', '9a9919')],
 'unused_traffic_spawns': [('AMBULANCE', 1328, '00000000', '0000803f'),
                           ('BUS', 1320, '00000000', '0000803f'),
                           ('BUS', 1324, '00000000', '0000803f'),
                           ('FIRETRUCK', 1312, '00000000', '0000803f')],
 'unused_skins': [('SPIDER', 229, '05', '06'),
                  ('SPIDER', 1353, '00', '06'),
                  ('SPIDERHP', 229, '05', '06'),
                  ('SPIDERHP', 1353, '00', '06'),
                  ('JAGUAR', 229, '05', '06'),
                  ('JAGUAR', 1353, '00', '07')],
 'nfs_edition_opponents': [('CORVETTEHP', 1312, '00000000', '0000803f'),
                           ('CORVETTEHP', 1316, '00000000', '0000803f'),
                           ('CORVETTEHP', 1320, '00000000', '0000803f'),
                           ('CORVETTEHP', 1324, '00000000', '0000803f'),
                           ('CORVETTEHP', 1328, '00000000', '0000803f'),
                           ('VIPERGTSHP', 1312, '00000000', '0000803f'),
                           ('VIPERGTSHP', 1316, '00000000', '0000803f'),
                           ('VIPERGTSHP', 1320, '00000000', '0000803f'),
                           ('VIPERGTSHP', 1324, '00000000', '0000803f'),
                           ('VIPERGTSHP', 1328, '00000000', '0000803f'),
                           ('CLK_GTRHP', 1312, '00000000', '0000803f'),
                           ('CLK_GTRHP', 1316, '00000000', '0000803f'),
                           ('CLK_GTRHP', 1320, '00000000', '0000803f'),
                           ('CLK_GTRHP', 1324, '00000000', '0000803f'),
                           ('CLK_GTRHP', 1328, '00000000', '0000803f'),
                           ('MCLARENHP', 1312, '00000000', '0000803f'),
                           ('MCLARENHP', 1316, '00000000', '0000803f'),
                           ('MCLARENHP', 1320, '00000000', '0000803f'),
                           ('MCLARENHP', 1324, '00000000', '0000803f'),
                           ('MCLARENHP', 1328, '00000000', '0000803f'),
                           ('MCLARENLMHP', 1312, '00000000', '0000803f'),
                           ('MCLARENLMHP', 1316, '00000000', '0000803f'),
                           ('MCLARENLMHP', 1320, '00000000', '0000803f'),
                           ('MCLARENLMHP', 1324, '00000000', '0000803f'),
                           ('MCLARENLMHP', 1328, '00000000', '0000803f'),
                           ('MUSTANGHP', 1312, '00000000', '0000803f'),
                           ('MUSTANGHP', 1316, '00000000', '0000803f'),
                           ('MUSTANGHP', 1320, '00000000', '0000803f'),
                           ('MUSTANGHP', 1324, '00000000', '0000803f'),
                           ('MUSTANGHP', 1328, '00000000', '0000803f'),
                           ('TS50HP', 1312, '00000000', '0000803f'),
                           ('TS50HP', 1316, '00000000', '0000803f'),
                           ('TS50HP', 1320, '00000000', '0000803f'),
                           ('TS50HP', 1324, '00000000', '0000803f'),
                           ('TS50HP', 1328, '00000000', '0000803f'),
                           ('HOLDENHP', 1312, '00000000', '0000803f'),
                           ('HOLDENHP', 1316, '00000000', '0000803f'),
                           ('HOLDENHP', 1320, '00000000', '0000803f'),
                           ('HOLDENHP', 1324, '00000000', '0000803f'),
                           ('HOLDENHP', 1328, '00000000', '0000803f'),
                           ('CARRERAGTHP', 1312, '00000000', '0000803f'),
                           ('CARRERAGTHP', 1316, '00000000', '0000803f'),
                           ('CARRERAGTHP', 1320, '00000000', '0000803f'),
                           ('CARRERAGTHP', 1324, '00000000', '0000803f'),
                           ('CARRERAGTHP', 1328, '00000000', '0000803f'),
                           ('SPIDERHP', 1312, '00000000', '0000803f'),
                           ('SPIDERHP', 1316, '00000000', '0000803f'),
                           ('SPIDERHP', 1320, '00000000', '0000803f'),
                           ('SPIDERHP', 1324, '00000000', '0000803f'),
                           ('SPIDERHP', 1328, '00000000', '0000803f'),
                           ('F50HP', 1312, '00000000', '0000803f'),
                           ('F50HP', 1316, '00000000', '0000803f'),
                           ('F50HP', 1320, '00000000', '0000803f'),
                           ('F50HP', 1324, '00000000', '0000803f'),
                           ('F50HP', 1328, '00000000', '0000803f'),
                           ('BARCHETTAHP', 1312, '00000000', '0000803f'),
                           ('BARCHETTAHP', 1316, '00000000', '0000803f'),
                           ('BARCHETTAHP', 1320, '00000000', '0000803f'),
                           ('BARCHETTAHP', 1324, '00000000', '0000803f'),
                           ('BARCHETTAHP', 1328, '00000000', '0000803f'),
                           ('JAGUARHP', 1312, '00000000', '0000803f'),
                           ('JAGUARHP', 1316, '00000000', '0000803f'),
                           ('JAGUARHP', 1320, '00000000', '0000803f'),
                           ('JAGUARHP', 1324, '00000000', '0000803f'),
                           ('JAGUARHP', 1328, '00000000', '0000803f'),
                           ('VANQUISHHP', 1312, '00000000', '0000803f'),
                           ('VANQUISHHP', 1316, '00000000', '0000803f'),
                           ('VANQUISHHP', 1320, '00000000', '0000803f'),
                           ('VANQUISHHP', 1324, '00000000', '0000803f'),
                           ('VANQUISHHP', 1328, '00000000', '0000803f'),
                           ('VAUXHALLHP', 1312, '00000000', '0000803f'),
                           ('VAUXHALLHP', 1316, '00000000', '0000803f'),
                           ('VAUXHALLHP', 1320, '00000000', '0000803f'),
                           ('VAUXHALLHP', 1324, '00000000', '0000803f'),
                           ('VAUXHALLHP', 1328, '00000000', '0000803f'),
                           ('OPELHP', 1312, '00000000', '0000803f'),
                           ('OPELHP', 1316, '00000000', '0000803f'),
                           ('OPELHP', 1320, '00000000', '0000803f'),
                           ('OPELHP', 1324, '00000000', '0000803f'),
                           ('OPELHP', 1328, '00000000', '0000803f'),
                           ('911TURBOHP', 1312, '00000000', '0000803f'),
                           ('911TURBOHP', 1316, '00000000', '0000803f'),
                           ('911TURBOHP', 1320, '00000000', '0000803f'),
                           ('911TURBOHP', 1324, '00000000', '0000803f'),
                           ('911TURBOHP', 1328, '00000000', '0000803f'),
                           ('ELISEHP', 1312, '00000000', '0000803f'),
                           ('ELISEHP', 1316, '00000000', '0000803f'),
                           ('ELISEHP', 1320, '00000000', '0000803f'),
                           ('ELISEHP', 1324, '00000000', '0000803f'),
                           ('ELISEHP', 1328, '00000000', '0000803f'),
                           ('CL55AMGHP', 1312, '00000000', '0000803f'),
                           ('CL55AMGHP', 1316, '00000000', '0000803f'),
                           ('CL55AMGHP', 1320, '00000000', '0000803f'),
                           ('CL55AMGHP', 1324, '00000000', '0000803f'),
                           ('CL55AMGHP', 1328, '00000000', '0000803f'),
                           ('DIABLOHP', 1312, '00000000', '0000803f'),
                           ('DIABLOHP', 1316, '00000000', '0000803f'),
                           ('DIABLOHP', 1320, '00000000', '0000803f'),
                           ('DIABLOHP', 1324, '00000000', '0000803f'),
                           ('DIABLOHP', 1328, '00000000', '0000803f'),
                           ('MURCIELAGOHP', 1312, '00000000', '0000803f'),
                           ('MURCIELAGOHP', 1316, '00000000', '0000803f'),
                           ('MURCIELAGOHP', 1320, '00000000', '0000803f'),
                           ('MURCIELAGOHP', 1324, '00000000', '0000803f'),
                           ('MURCIELAGOHP', 1328, '00000000', '0000803f')]}

SLUS_PATCH_DATA = [(539840, 'c0bd1646', '00000000'),
 (539874, '050c', '0010'),
 (723144, '00', '0b'),
 (723147, '00bc27080c000000', '103c1803003e2805'),
 (723156, '2d2040', '251865'),
 (730732, '0c', '03'),
 (1760150, '545f46524f4e5400000043', '520043415246585f425245'),
 (1760162, '5246585f425245414b5f57494e444f57', '4b5f57494e444f575f4c4546545f4652')]

@dataclass(frozen=True)
class RecordPatch:
    car_id: str
    rel_offset: int
    original: bytes
    patched: bytes


@dataclass(frozen=True)
class AbsolutePatch:
    offset: int
    original: bytes
    patched: bytes


@dataclass
class PatchResult:
    globalb_path: Path
    globalb_lzc_path: Path
    slus_path: Optional[Path]
    selected_groups: List[str]
    globalb_changed_bytes: int
    globalb_lzc_changed_bytes: int
    slus_changed_bytes: int
    report_path: Path


OPTION_INFO = {
    "traffic_core": (
        "Enable 15 playable traffic vehicles",
        "Patches matching records in both GLOBALB.BUN and GLOBALB.LZC. The executable patch is required for this option.",
    ),
    "large_vehicle_cameras": (
        "Apply large-vehicle camera fixes",
        "Applies the known close/far camera data for ambulance, bus, firetruck, minivan, panel van, parcel van, and SUV.",
    ),
    "bus_handling": (
        "Apply BUS handling fix",
        "Applies the BUS stability/behavior values from the public mod.",
    ),
    "unused_traffic_spawns": (
        "Spawn unused ambulance, bus, and firetruck traffic",
        "Enables the known course/environment spawn flags for the three unused traffic vehicles.",
    ),
    "unused_skins": (
        "Enable known unused skins",
        "Enables the mapped Ferrari 360 Spider/Modena and Jaguar XKR skin entries. Use the NFS Edition wizard under Mods for the M5 and Z8.",
    ),
    "nfs_edition_opponents": (
        "Allow NFS Edition opponents",
        "Sets the mapped NFS Edition opponent eligibility/weight fields. Two unresolved bytes from the original XDELTA are intentionally not guessed.",
    ),
    "slus_runtime": (
        "Apply required executable patch",
        "Required for parity with the working XDELTA. Applies the exact mapped SLUS_203.62 byte changes; this disables visible car deformation and may include inseparable later-version behavior changes.",
    ),
}

DEFAULT_SELECTED = {
    "traffic_core",
    "large_vehicle_cameras",
    "bus_handling",
    "unused_traffic_spawns",
    "unused_skins",
    "nfs_edition_opponents",
    "slus_runtime",
}


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _read_cstr(data: bytes, offset: int, size: int) -> str:
    return data[offset:offset + size].split(b"\0", 1)[0].decode("ascii", errors="replace")


def detect_record_offsets(data: bytes) -> Dict[str, int]:
    records: Dict[str, int] = {}
    for match in GEOM_PATH_RE.finditer(data):
        rec = match.start() - 0x40
        if rec < 0 or rec + RECORD_SIZE > len(data):
            continue
        car_id = _read_cstr(data, rec, 0x20)
        geom = _read_cstr(data, rec + 0x40, 0x20)
        if car_id and "GEOMETRY.BIN" in geom.upper():
            records[car_id.upper()] = rec
    return records


def _record_patches(group: str) -> List[RecordPatch]:
    return [
        RecordPatch(car.upper(), int(rel), bytes.fromhex(original), bytes.fromhex(patched))
        for car, rel, original, patched in PATCH_GROUP_DATA[group]
    ]


def _slus_patches() -> List[AbsolutePatch]:
    return [
        AbsolutePatch(int(offset), bytes.fromhex(original), bytes.fromhex(patched))
        for offset, original, patched in SLUS_PATCH_DATA
    ]


def _slice_state(current: bytes, original: bytes, patched: bytes) -> str:
    if current == patched:
        return "patched"
    if current == original:
        return "stock"
    return "conflict"


def analyze_globalb_group(data: bytes, group: str) -> Dict[str, int | str]:
    records = detect_record_offsets(data)
    counts = {"stock": 0, "patched": 0, "conflict": 0, "missing": 0}
    for op in _record_patches(group):
        base = records.get(op.car_id)
        if base is None:
            counts["missing"] += 1
            continue
        start = base + op.rel_offset
        current = data[start:start + len(op.original)]
        counts[_slice_state(current, op.original, op.patched)] += 1
    if counts["conflict"] or counts["missing"]:
        status = "Conflict"
    elif counts["patched"] and counts["stock"]:
        status = "Partial"
    elif counts["patched"]:
        status = "Applied"
    else:
        status = "Not applied"
    return {**counts, "status": status}


def analyze_slus(data: bytes) -> Dict[str, int | str]:
    counts = {"stock": 0, "patched": 0, "conflict": 0, "missing": 0}
    for op in _slus_patches():
        if op.offset + len(op.original) > len(data):
            counts["missing"] += 1
            continue
        current = data[op.offset:op.offset + len(op.original)]
        counts[_slice_state(current, op.original, op.patched)] += 1
    if counts["conflict"] or counts["missing"]:
        status = "Conflict"
    elif counts["patched"] and counts["stock"]:
        status = "Partial"
    elif counts["patched"]:
        status = "Applied"
    else:
        status = "Not applied"
    return {**counts, "status": status}


def _ensure_backups(path: Path) -> Tuple[Path, Path]:
    normal = path.with_suffix(path.suffix + ".bak")
    dedicated = path.with_suffix(path.suffix + ".traffic_patch.bak")
    if not normal.exists():
        shutil.copyfile(path, normal)
    if not dedicated.exists():
        shutil.copyfile(path, dedicated)
    return normal, dedicated


def _patch_globalb_data(raw: bytes, groups: Sequence[str], *, source_label: str) -> Tuple[bytes, int, List[str]]:
    records = detect_record_offsets(raw)
    if len(records) < 60:
        raise RuntimeError(
            f"{source_label} does not look like the expected PS2 car database: "
            f"only {len(records)} records found."
        )
    data = bytearray(raw)
    changed = 0
    messages: List[str] = []
    conflicts: List[str] = []
    for group in groups:
        for op in _record_patches(group):
            base = records.get(op.car_id)
            if base is None:
                conflicts.append(f"{source_label} / {group}: missing record {op.car_id}")
                continue
            offset = base + op.rel_offset
            current = bytes(data[offset:offset + len(op.original)])
            state = _slice_state(current, op.original, op.patched)
            if state == "conflict":
                conflicts.append(
                    f"{source_label} / {group}: {op.car_id} +0x{op.rel_offset:03X} "
                    f"contains {current.hex()}, expected stock {op.original.hex()} "
                    f"or patched {op.patched.hex()}"
                )
                continue
            if state == "stock":
                data[offset:offset + len(op.patched)] = op.patched
                changed += sum(a != b for a, b in zip(current, op.patched))
        messages.append(f"{source_label} / {group}: {len(_record_patches(group))} mapped write(s)")
    if conflicts:
        raise RuntimeError(
            "Patch validation failed; no GLOBALB changes were written:\n\n"
            + "\n".join(conflicts[:20])
        )
    return bytes(data), changed, messages


def apply_globalb_groups(path: Path, groups: Sequence[str]) -> Tuple[int, List[str]]:
    patched, changed, messages = _patch_globalb_data(
        path.read_bytes(), groups, source_label="GLOBALB.BUN"
    )
    _ensure_backups(path)
    path.write_bytes(patched)
    if path.read_bytes() != patched:
        raise RuntimeError("GLOBALB.BUN verification failed after writing.")
    return changed, messages


def apply_globalb_lzc_groups(path: Path, groups: Sequence[str]) -> Tuple[int, List[str]]:
    template = path.read_bytes()
    unpacked = decompress_lzc_bytes(template)
    patched, changed, messages = _patch_globalb_data(
        unpacked, groups, source_label="GLOBALB.LZC"
    )
    rebuilt = build_lzc_bytes(
        patched,
        template=template,
        preserve_template_size=True,
    )
    if len(rebuilt) != len(template):
        raise RuntimeError(
            f"GLOBALB.LZC rebuilt to {len(rebuilt):,} bytes; expected the original "
            f"fixed slot size of {len(template):,}."
        )
    if decompress_lzc_bytes(rebuilt) != patched:
        raise RuntimeError("GLOBALB.LZC verification failed before writing.")
    _ensure_backups(path)
    path.write_bytes(rebuilt)
    saved = path.read_bytes()
    if saved != rebuilt or decompress_lzc_bytes(saved) != patched:
        raise RuntimeError("GLOBALB.LZC verification failed after writing.")
    header = parse_lzc_header(saved)
    messages.append(
        f"GLOBALB.LZC rebuilt: packed={header.packed_size:,}, "
        f"slot={header.file_size:,}, padding={header.padding_size:,}"
    )
    return changed, messages

def _prepare_slus(raw: bytes) -> Tuple[bytes, int, List[str]]:
    data = bytearray(raw)
    changed = 0
    conflicts: List[str] = []
    for op in _slus_patches():
        if op.offset + len(op.original) > len(data):
            conflicts.append(f"SLUS offset 0x{op.offset:X} is outside the file")
            continue
        current = bytes(data[op.offset:op.offset + len(op.original)])
        state = _slice_state(current, op.original, op.patched)
        if state == "conflict":
            conflicts.append(
                f"SLUS 0x{op.offset:X} contains {current.hex()}, expected {op.original.hex()} or {op.patched.hex()}"
            )
        elif state == "stock":
            data[op.offset:op.offset + len(op.patched)] = op.patched
            changed += sum(a != b for a, b in zip(current, op.patched))
    if conflicts:
        raise RuntimeError("Executable patch validation failed; no SLUS changes were written:\n\n" + "\n".join(conflicts))
    return bytes(data), changed, [f"SLUS runtime patch: {len(_slus_patches())} mapped range(s)"]


def _commit_traffic(updates):
    """Validate every baseline first and restore this session's bytes on failure."""
    from direct_iso import _atomic
    for path, (before, after) in updates.items():
        if path.read_bytes() != before:
            raise RuntimeError(f"{path.name} changed during patching. Refresh and try again.")
        _ensure_backups(path)
    written = []
    try:
        for path, (before, after) in updates.items():
            if before != after:
                _atomic(path, after)
                written.append(path)
            if path.read_bytes() != after:
                raise RuntimeError(f"Read-back failed for {path.name}.")
    except Exception:
        for path in reversed(written):
            _atomic(path, updates[path][0])
        raise


def apply_slus_patch(path: Path) -> Tuple[int, List[str]]:
    raw = path.read_bytes()
    payload, changed, notes = _prepare_slus(raw)
    _commit_traffic({path: (raw, payload)})
    return changed, notes


def find_workspace_files(workspace: Path) -> Tuple[Path, Path, Optional[Path]]:
    zzroot = workspace / "zzdata_extracted"
    if not zzroot.exists():
        raise RuntimeError("Run Unpack ZZDATA first; the active workspace has no zzdata_extracted folder.")
    buns = [p for p in zzroot.rglob("GLOBALB.BUN") if p.is_file()]
    lzcs = [p for p in zzroot.rglob("GLOBALB.LZC") if p.is_file()]
    if len(buns) != 1:
        raise RuntimeError(
            f"Expected exactly one GLOBALB.BUN in the active ZZDATA extraction; found {len(buns)}."
        )
    if len(lzcs) != 1:
        raise RuntimeError(
            f"Expected exactly one GLOBALB.LZC in the active ZZDATA extraction; found {len(lzcs)}."
        )
    slus = workspace / "iso_archives" / "SLUS_203.62"
    return buns[0], lzcs[0], slus if slus.exists() else None


def apply_selected_options(
    workspace: Path,
    selected: Sequence[str],
    log: Callable[[str], None] = print,
) -> PatchResult:
    selected_set = set(selected)
    if "traffic_core" in selected_set and "slus_runtime" not in selected_set:
        raise RuntimeError(
            "The playable-traffic core requires the mapped SLUS_203.62 patch. "
            "Select 'Apply required executable patch' and try again."
        )

    globalb_groups = [g for g in PATCH_GROUP_DATA if g in selected_set]
    globalb_path, globalb_lzc_path, slus_path = find_workspace_files(workspace)
    before_globalb = _sha256_file(globalb_path)
    before_lzc = _sha256_file(globalb_lzc_path)
    before_slus = _sha256_file(slus_path) if slus_path else None
    globalb_changed = 0
    lzc_changed = 0
    slus_changed = 0
    notes: List[str] = []

    updates = {}
    if "slus_runtime" in selected_set:
        if not slus_path:
            raise RuntimeError("Missing SLUS_203.62. Open the NTSC-U ISO first.")
        exe = slus_path.read_bytes()
        patched_exe, slus_changed, slus_notes = _prepare_slus(exe)
        updates[slus_path] = (exe, patched_exe)
        notes.extend(slus_notes)

    if globalb_groups:
        bun = globalb_path.read_bytes()
        lzc = globalb_lzc_path.read_bytes()
        if bun != decompress_lzc_bytes(lzc):
            raise RuntimeError("GLOBALB.BUN and GLOBALB.LZC disagree. Synchronize them before patching.")
        patched, globalb_changed, bun_notes = _patch_globalb_data(
            bun, globalb_groups, source_label="GLOBALB"
        )
        lzc_changed = globalb_changed
        rebuilt = build_lzc_bytes(patched, template=lzc) if globalb_changed else lzc
        if decompress_lzc_bytes(rebuilt) != patched:
            raise RuntimeError("Traffic GLOBALB pair failed verification.")
        updates[globalb_path] = (bun, patched)
        updates[globalb_lzc_path] = (lzc, rebuilt)
        notes.extend(bun_notes)

    _commit_traffic(updates)
    log(f"Traffic workspace saved: {globalb_changed} GLOBALB bytes, {slus_changed} SLUS bytes changed.")
    report_dir = workspace / "build" / "TRAFFIC_PATCH"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / "TRAFFIC_PATCH_REPORT.txt"
    lines = [
        "NFS HP2 PS2 Traffic / Unlock Patch Report",
        f"Created: {datetime.now().isoformat(timespec='seconds')}",
        f"GLOBALB.BUN: {globalb_path}",
        f"GLOBALB.LZC: {globalb_lzc_path}",
        f"SLUS_203.62: {slus_path or '(not present)'}",
        f"Selected options: {', '.join(selected) if selected else '(none)'}",
        f"GLOBALB.BUN changed bytes this run: {globalb_changed}",
        f"GLOBALB.LZC changed unpacked bytes this run: {lzc_changed}",
        f"SLUS changed bytes this run: {slus_changed}",
        f"GLOBALB.BUN SHA256 before: {before_globalb}",
        f"GLOBALB.BUN SHA256 after:  {_sha256_file(globalb_path)}",
        f"GLOBALB.LZC SHA256 before: {before_lzc}",
        f"GLOBALB.LZC SHA256 after:  {_sha256_file(globalb_lzc_path)}",
    ]
    if slus_path:
        lines += [
            f"SLUS SHA256 before: {before_slus}",
            f"SLUS SHA256 after:  {_sha256_file(slus_path)}",
        ]
    lines += [
        "",
        *notes,
        "",
        "Compatibility mode: matching semantic fields were patched in both GLOBALB.BUN and GLOBALB.LZC.",
        "The original public XDELTA changed GLOBALB.BUN and SLUS_203.62, but did not change GLOBALB.LZC.",
    ]
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return PatchResult(
        globalb_path,
        globalb_lzc_path,
        slus_path,
        list(selected),
        globalb_changed,
        lzc_changed,
        slus_changed,
        report_path,
    )


def restore_traffic_backups(workspace: Path, log: Callable[[str], None] = print) -> List[Path]:
    globalb_path, globalb_lzc_path, slus_path = find_workspace_files(workspace)
    restored: List[Path] = []
    for path in [globalb_path, globalb_lzc_path]:
        backup = path.with_suffix(path.suffix + ".traffic_patch.bak")
        if backup.exists():
            shutil.copyfile(backup, path)
            restored.append(path)
            log(f"Restored pre-traffic-patch backup: {path}")

    # Restore only the mapped traffic executable ranges instead of copying the
    # entire SLUS backup. This preserves independent widescreen, nitrous,
    # catchup, control-layout, FPS, and save-prompt patches applied later.
    if slus_path is not None and slus_path.exists():
        data = bytearray(slus_path.read_bytes())
        conflicts: List[str] = []
        changed = 0
        for op in _slus_patches():
            current = bytes(data[op.offset:op.offset + len(op.original)])
            state = _slice_state(current, op.original, op.patched)
            if state == "conflict":
                conflicts.append(
                    f"SLUS 0x{op.offset:X} contains {current.hex()}, expected {op.original.hex()} or {op.patched.hex()}"
                )
            elif state == "patched":
                data[op.offset:op.offset + len(op.original)] = op.original
                changed += sum(a != b for a, b in zip(current, op.original))
        if conflicts:
            raise RuntimeError(
                "Traffic executable restore validation failed; SLUS was not changed:\n\n"
                + "\n".join(conflicts)
            )
        if changed:
            slus_path.write_bytes(data)
            if slus_path.read_bytes() != bytes(data):
                raise RuntimeError("SLUS traffic-patch restore verification failed.")
            restored.append(slus_path)
            log(f"Removed mapped traffic executable patch bytes while preserving other SLUS patches: {slus_path}")

    if not restored:
        raise RuntimeError("No traffic patch backups or applied executable ranges were found in this workspace.")
    return restored


# Failed camera activation experiments remain in the low-level manifest only so
# older patched workspaces can be detected and restored exactly. They are not
# offered as public release options.
ARCHIVED_CAMERA_PATCH_KEYS = frozenset({
    "developer_camera_cycle",
    "debug_menu_camera_cycle",
})
PUBLIC_SLUS_GAME_PATCH_ORDER = tuple(
    key for key in SLUS_GAME_PATCH_ORDER if key not in ARCHIVED_CAMERA_PATCH_KEYS
)


CHEAT_CODES: List[Tuple[str, str]] = [
    ("Aston Martin V12 Vanquish", "R2, Right, R2, Right, Triangle, Left, Triangle, Left"),
    ("BMW Z8", "Square, Right, Square, Right, R2, Triangle, R2, Triangle"),
    ("Carrera GT NFS", "R2, Triangle, Triangle, Triangle, R1, Square, Square, Triangle"),
    ("Championship Event 31", "L1, Square, R2, R2, R2, R1, L1, Square"),
    ("Chrome Cars", "L2, R2, Left, Square, Left, Left, Left, R2"),
    ("CLK GTR NFS", "Triangle, Left, Left, Left, L1, L2, L2, Left"),
    ("F1 LM NFS", "R1, Square x3, R2, Left x2, Square"),
    ("Ferrari 360 Modena", "Left, Square x3, R1, L2 x2, Square"),
    ("Ferrari F50", "L1, Triangle, L1, Triangle, Right, L2, Right, L2"),
    ("Ferrari F550", "L1, Square, L1, Square, Right, R1, Right, R1"),
    ("Ford TS50", "Right, Left, Right, Left, R2, Square, R2, Square"),
    ("Heavy Fog", "Triangle, Square, Right, R2, Right x3, Square"),
    ("HSV Coupe GTS", "L1, L2, L1, L2, R1, Triangle, R1, Triangle"),
    ("Lamborghini Diablo 6.0 VT", "Right, R2, Right, R2, R1, L1, R1, L1"),
    ("McLaren F1 LM", "Square, L1, Square, L1, Triangle, Right, Triangle, Right"),
    ("McLaren F1 NFS", "Left, Triangle x3, L2, Square x2, Triangle"),
    ("Mercedes CL55 AMG", "L1, Right, L1, Right, L2, Square, L2, Square"),
    ("Mercedes CLK GTR", "R2, R1, R2, R1, Left, Triangle, Left, Triangle"),
    ("Motion Blur Effect", "L2, L1, R1, Square, R1 x3, L1"),
    ("Murcielago NFS", "L1, R2 x3, Left, Square x2, R2"),
    ("Porsche Carrera GT", "Left, Right, Left, Right, R1, R2, R1, R2"),
    ("Pursuit Mustang Cobra R", "Left, Square, Left, Square, R2, R1, R2, R1"),
    ("R/C Car", "Right, Triangle, L1, R1, L1 x3, Triangle"),
    ("Racer Bonus Event", "Right, Square, Left x3, R2, Right, Square"),
    ("Corvette Z06", "Left, R2, Left, R2, L1, R1, L1, R1"),
    ("Ferrari 360 Spider", "R2, Square, R2, Square, Triangle, L2, Triangle, L2"),
    ("Lotus Elise", "Triangle, R2, Triangle, R2, Left, Square, Left, Square"),
    ("McLaren F1", "Triangle, L1, Triangle, L1, R1, Left, R1, Left"),
    ("Video Mode", "L1, R1, Right, Square, Right x3, R1"),
]


class TrafficUnlockerDialog(tk.Toplevel if tk else object):
    def __init__(
        self,
        master,
        get_workspace: Callable[[], Optional[Path]],
        log: Callable[[str], None],
        on_applied: Optional[Callable[[], None]] = None,
        initial_tab: str = "patch",
        before_write: Optional[Callable[[Path], None]] = None,
    ):
        if tk is None:  # pragma: no cover
            raise RuntimeError("Tkinter is unavailable")
        super().__init__(master)
        self.title("Game Patches, Traffic Cars, Unlocks, and Cheats")
        self.geometry("1180x860")
        self.minsize(940, 700)
        self.transient(master)
        self.get_workspace = get_workspace
        self.bound_workspace = get_workspace()
        self.before_write = before_write
        self.log = log
        self.on_applied = on_applied
        self.initial_tab = initial_tab
        self.option_vars: Dict[str, tk.BooleanVar] = {
            key: tk.BooleanVar(value=key in DEFAULT_SELECTED) for key in OPTION_INFO
        }
        self.slus_option_vars: Dict[str, tk.BooleanVar] = {
            key: tk.BooleanVar(value=False)
            for key in PUBLIC_SLUS_GAME_PATCH_ORDER
            if not SLUS_GAME_PATCH_GROUPS[key].variant_family
        }
        self.helicopter_payload_choices: Dict[str, Optional[str]] = {"Retail": None}
        self.helicopter_payload_display_by_key: Dict[str, str] = {}
        for key in SLUS_GAME_PATCH_VARIANT_FAMILIES.get("helicopter_payload", ()):
            group = SLUS_GAME_PATCH_GROUPS[key]
            display = f"{group.variant_label or group.label} [{group.verification_status}]"
            self.helicopter_payload_choices[display] = key
            self.helicopter_payload_display_by_key[key] = display
        self.helicopter_payload_var = tk.StringVar(value="Retail")

        self.bethecop_timer_choices: Dict[str, Optional[str]] = {"Retail": None}
        self.bethecop_timer_display_by_key: Dict[str, str] = {}
        for key in SLUS_GAME_PATCH_VARIANT_FAMILIES.get("bethecop_timer", ()):
            group = SLUS_GAME_PATCH_GROUPS[key]
            display = f"{group.variant_label or group.label} [{group.verification_status}]"
            self.bethecop_timer_choices[display] = key
            self.bethecop_timer_display_by_key[key] = display
        self.bethecop_timer_var = tk.StringVar(value="Retail")
        self.status_var = tk.StringVar(value="Analyze the active workspace before applying patches.")
        self.research_catalog_views: Dict[str, dict] = {}
        self._build_ui()
        self.after_idle(self.analyze)
        if HAS_SLUS_CATALOG:
            self.after_idle(self.analyze_game_patches)

    def _workspace(self) -> Path:
        ws = self.get_workspace()
        if ws is None:
            raise RuntimeError("Open an ISO/workspace first.")
        if ws != self.bound_workspace:
            raise RuntimeError("Active workspace changed. Close and reopen Game Patches.")
        return Path(ws)

    def _write_target(self):
        ws = self._workspace()
        if self.before_write:
            self.before_write(ws)
        return ws

    def verify_iso(self):
        from traffic_verify import verify_image
        disc = getattr(self.master, "direct", None)
        saved = self.master.settings.get("direct_outputs", {}).get(disc.key) if disc else None
        if not saved:
            saved = self.master.settings.get("last_iso_output")
        options = {}
        if saved:
            options.update(initialdir=str(Path(saved).parent), initialfile=Path(saved).name)
        path = filedialog.askopenfilename(parent=self, title="Check traffic in a saved ISO",
                                          filetypes=[("Disc image", "*.iso")], **options)
        if not path:
            return
        try:
            check = verify_image(Path(path), names=disc.files if disc else ())
            self.log("Traffic read-back • " + check.detail())
            show = messagebox.showinfo if check.ready else messagebox.showwarning
            show("Saved ISO • traffic data present" if check.ready else "Saved ISO • traffic unlock incomplete",
                 check.detail(), parent=self)
        except Exception as exc:
            messagebox.showerror("Could not verify saved ISO", str(exc), parent=self)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        notebook = ttk.Notebook(self)
        self.notebook = notebook
        notebook.grid(row=0, column=0, sticky="nsew", padx=8, pady=8)

        patch_tab = ttk.Frame(notebook, padding=8)
        game_patch_tab = ttk.Frame(notebook, padding=8)
        developer_tab = ttk.Frame(notebook, padding=8)
        hidden_eggs_tab = ttk.Frame(notebook, padding=8)
        track_replay_tab = ttk.Frame(notebook, padding=8)
        cheat_tab = ttk.Frame(notebook, padding=8)
        notes_tab = ttk.Frame(notebook, padding=8)
        notebook.add(patch_tab, text="Traffic / Vehicle Unlocks")
        notebook.add(game_patch_tab, text="Console SLUS Patches")
        notebook.add(developer_tab, text="Developer Tools")
        notebook.add(hidden_eggs_tab, text="Hidden Easter Eggs")
        notebook.add(track_replay_tab, text="Track / Replay Lab")
        notebook.add(cheat_tab, text="Cheat Code Reference")
        notebook.add(notes_tab, text="File Roles / Notes")
        tab_lookup = {
            "patch": patch_tab,
            "game": game_patch_tab,
            "developer": developer_tab,
            "hidden": hidden_eggs_tab,
            "lab": track_replay_tab,
            "cheats": cheat_tab,
            "notes": notes_tab,
        }
        notebook.select(tab_lookup.get(self.initial_tab, patch_tab))

        patch_tab.columnconfigure(0, weight=1)
        patch_tab.rowconfigure(2, weight=1)
        ttk.Label(
            patch_tab,
            text="Apply updates the workspace. Close this window and use Save ISO. "
                 "Check saved ISO reads the actual game image. Unchecked options stay unchanged.",
            justify="left",
            wraplength=780,
        ).grid(row=0, column=0, sticky="ew", pady=(0, 8))

        options = ttk.LabelFrame(patch_tab, text="Options", padding=8)
        options.grid(row=1, column=0, sticky="ew")
        options.columnconfigure(0, weight=1)
        for row, (key, (label, note)) in enumerate(OPTION_INFO.items()):
            line = ttk.Frame(options)
            line.grid(row=row, column=0, sticky="ew", pady=3)
            line.columnconfigure(0, weight=1)
            ttk.Checkbutton(line, text=label, variable=self.option_vars[key]).grid(row=0, column=0, sticky="w")
            ttk.Label(line, text=note, foreground="#555", justify="left", wraplength=730).grid(
                row=1, column=0, sticky="ew", padx=(24, 0)
            )

        status_box = ttk.LabelFrame(patch_tab, text="Workspace • checkboxes choose what to apply", padding=6)
        status_box.grid(row=2, column=0, sticky="nsew", pady=(8, 0))
        status_box.columnconfigure(0, weight=1)
        status_box.rowconfigure(1, weight=1)
        ttk.Label(status_box, textvariable=self.status_var, wraplength=760, justify="left").grid(row=0, column=0, sticky="ew")
        self.status_tree = ttk.Treeview(status_box, columns=("option", "status", "stock", "patched", "conflict"), show="headings", height=8)
        for col, text, width in (
            ("option", "Option", 310), ("status", "BUN / LZC status", 150), ("stock", "Stock B/L", 80), ("patched", "Patched B/L", 90), ("conflict", "Conflict B/L", 90)
        ):
            self.status_tree.heading(col, text=text)
            self.status_tree.column(col, width=width, anchor=("w" if col == "option" else "center"), stretch=(col == "option"))
        self.status_tree.grid(row=1, column=0, sticky="nsew", pady=(5, 0))
        status_ybar = ttk.Scrollbar(status_box, orient="vertical", command=self.status_tree.yview)
        status_ybar.grid(row=1, column=1, sticky="ns", pady=(5, 0))
        self.status_tree.configure(yscrollcommand=status_ybar.set)

        actions = ttk.Frame(patch_tab)
        actions.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(actions, text="Refresh status", command=self.analyze).pack(side="left")
        ttk.Button(actions, text="Apply selected options", command=self.apply).pack(side="left", padx=6)
        ttk.Button(actions, text="Check saved ISO…", command=self.verify_iso).pack(side="left", padx=(0, 6))
        ttk.Button(actions, text="Restore pre-patch backups", command=self.restore).pack(side="left")
        ttk.Button(actions, text="Close", command=self.destroy).pack(side="right")

        if HAS_SLUS_CATALOG:
            self._build_console_tabs(game_patch_tab, developer_tab, hidden_eggs_tab, track_replay_tab)
        else:
            for tab in (game_patch_tab, developer_tab, hidden_eggs_tab, track_replay_tab):
                notebook.forget(tab)

        cheat_tab.columnconfigure(0, weight=1)
        cheat_tab.rowconfigure(2, weight=1)
        ttk.Label(
            cheat_tab,
            text="These retail PS2 button combinations are already enabled by the game. Enter them at the main menu. "
                 "This tab is a reference; it does not modify the ISO or save file.",
            justify="left", wraplength=780,
        ).grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self.cheat_filter = tk.StringVar()
        self.cheat_filter.trace_add("write", lambda *_: self._populate_cheats())
        ttk.Entry(cheat_tab, textvariable=self.cheat_filter).grid(row=1, column=0, sticky="ew", pady=(0, 5))
        cheat_frame = ttk.Frame(cheat_tab)
        cheat_frame.grid(row=2, column=0, sticky="nsew")
        cheat_frame.columnconfigure(0, weight=1)
        cheat_frame.rowconfigure(0, weight=1)
        self.cheat_tree = ttk.Treeview(cheat_frame, columns=("effect", "code"), show="headings", selectmode="browse")
        self.cheat_tree.heading("effect", text="Effect / Unlock")
        self.cheat_tree.heading("code", text="Main-menu code")
        self.cheat_tree.column("effect", width=230, stretch=False)
        self.cheat_tree.column("code", width=500, stretch=True)
        self.cheat_tree.grid(row=0, column=0, sticky="nsew")
        ybar = ttk.Scrollbar(cheat_frame, orient="vertical", command=self.cheat_tree.yview)
        ybar.grid(row=0, column=1, sticky="ns")
        self.cheat_tree.configure(yscrollcommand=ybar.set)
        ttk.Button(cheat_tab, text="Copy selected code", command=self.copy_cheat).grid(row=3, column=0, sticky="w", pady=(6, 0))
        self._populate_cheats()

        notes_tab.columnconfigure(0, weight=1)
        text = tk.Text(notes_tab, wrap="word", height=20)
        text.grid(row=0, column=0, sticky="nsew")
        notes_tab.rowconfigure(0, weight=1)
        text.insert(
            "1.0",
            "GLOBALB.BUN versus GLOBALB.LZC\n\n"
            "The public traffic-car XDELTA modifies GLOBALB.BUN and SLUS_203.62, but not GLOBALB.LZC. "
            "Console testing has confirmed that GLOBALB.LZC is authoritative for several runtime systems, "
            "and both files contain the same 64 records at the same offsets. v0.12.4 therefore patches "
            "matching semantic fields in both copies as a compatibility measure.\n\n"
            "Current evidence:\n"
            "- GLOBALB.LZC: confirmed runtime handling/physics, gear ratios, curves, and wheel fitment.\n"
            "- GLOBALB.BUN: one database copy targeted by the public XDELTA.\n"
            "- SLUS_203.62: required executable-side changes from the working XDELTA.\n\n"
            "BMW M5/Z8 cut NFS Editions\n\n"
            "They are excluded for now. The supplied XDELTA replaces existing records rather than proving safe new-car insertion. "
            "Adding new records would require mapping frontend arrays, IDs, unlock tables, geometry, textures, audio, and hard-coded limits.\n\n"
            "Permanent console SLUS patches\n\n"
            "The Console SLUS Patches tab translates known PNACH memory writes into validated ELF file offsets and writes them directly into SLUS_203.62. "
            "This makes widescreen, nitrous, catchup, controls, and convenience patches usable from a rebuilt disc instead of requiring PCSX2 cheats. "
            "The 60 FPS code is permanent too, but original PS2 hardware may not sustain its target frame rate.\n\n"
            "Helicopter payload research\n\n"
            "The uploaded NTSC-U executable contains separate helicopter weapon profiles and code paths for missile, SmokeBomb/barrel, and DroppedSpikes payloads. "
            "The two mutually exclusive same-size options either zero the salvo counts for the two barrel profiles or redirect those profile types to the existing DroppedSpikes path. "
            "The spike-strip replacement is confirmed in PCSX2 You're the Cop mode: the helicopter spawns and drops working spike strips. The no-drop variant still needs separate runtime validation.\n\n"
            "Split-screen You're the Cop timer\n\n"
            "The Retail, 30, 60, and 90 minute selector patches the dedicated timer initialization code in SLUS_203.62. "
            "The presets set a fixed countdown while leaving damage, bust counts, and pursuit rules unchanged. "
            "Only one preset can be active, and Retail restores the original track-dependent calculation.\n\n"
            "Female driver\n\n"
            "The known PC female-driver mod replaces the driver model; it is not evidence of a hidden retail toggle. "
            "PS2 driver strings/assets are worth investigating later, but this traffic patcher does not change them."
        )
        text.config(state="disabled")

    def _build_console_tabs(self, game_patch_tab, developer_tab, hidden_eggs_tab, track_replay_tab):
        game_patch_tab.columnconfigure(0, weight=1)
        game_patch_tab.rowconfigure(2, weight=1)
        ttk.Label(
            game_patch_tab,
            text="These options permanently patch workspace/iso_archives/SLUS_203.62, so they work from a rebuilt disc on real PS2 hardware and in PCSX2. "
                 "Apply synchronizes the checkboxes: checked patches are installed and unchecked patches are removed without undoing the separate traffic patch.",
            justify="left",
            wraplength=900,
        ).grid(row=0, column=0, sticky="ew", pady=(0, 8))

        slus_options_wrap = ttk.Frame(game_patch_tab)
        slus_options_wrap.grid(row=1, column=0, sticky="nsew")
        slus_options_wrap.columnconfigure(0, weight=1)
        slus_options_wrap.rowconfigure(0, weight=1)
        slus_options_canvas = tk.Canvas(
            slus_options_wrap,
            height=360,
            highlightthickness=0,
            borderwidth=0,
        )
        slus_options_canvas.grid(row=0, column=0, sticky="nsew")
        slus_options_scroll = ttk.Scrollbar(
            slus_options_wrap,
            orient="vertical",
            command=slus_options_canvas.yview,
        )
        slus_options_scroll.grid(row=0, column=1, sticky="ns")
        slus_options_canvas.configure(yscrollcommand=slus_options_scroll.set)
        slus_options = ttk.LabelFrame(slus_options_canvas, text="Permanent executable patches", padding=8)
        slus_options.columnconfigure(0, weight=1)
        slus_options_window = slus_options_canvas.create_window(
            (0, 0), window=slus_options, anchor="nw"
        )
        slus_options.bind(
            "<Configure>",
            lambda _event: slus_options_canvas.configure(
                scrollregion=slus_options_canvas.bbox("all")
            ),
        )
        slus_options_canvas.bind(
            "<Configure>",
            lambda event: slus_options_canvas.itemconfigure(
                slus_options_window, width=event.width
            ),
        )
        option_row = 0
        for key in PUBLIC_SLUS_GAME_PATCH_ORDER:
            group = SLUS_GAME_PATCH_GROUPS[key]
            if group.variant_family:
                continue
            line = ttk.Frame(slus_options)
            line.grid(row=option_row, column=0, sticky="ew", pady=3)
            option_row += 1
            line.columnconfigure(0, weight=1)
            ttk.Checkbutton(
                line,
                text=f"[{group.verification_status}] {group.label}",
                variable=self.slus_option_vars[key],
                command=lambda selected_key=key: self._on_slus_patch_toggle(selected_key),
            ).grid(row=0, column=0, sticky="w")
            ttk.Label(
                line,
                text=f"{group.description}  {group.console_note}",
                foreground=(
                    "#8a3b00"
                    if key == "fps_60" or group.verification_status in {"Research", "Experimental"}
                    else "#555"
                ),
                justify="left",
                wraplength=850,
            ).grid(row=1, column=0, sticky="ew", padx=(24, 0))

        helicopter_line = ttk.LabelFrame(slus_options, text="Helicopter payload preset", padding=8)
        helicopter_line.grid(row=option_row, column=0, sticky="ew", pady=(8, 3))
        option_row += 1
        helicopter_line.columnconfigure(1, weight=1)
        ttk.Label(helicopter_line, text="Weapon behavior:").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.helicopter_payload_combo = ttk.Combobox(
            helicopter_line,
            textvariable=self.helicopter_payload_var,
            values=list(self.helicopter_payload_choices),
            state="readonly",
            width=43,
        )
        self.helicopter_payload_combo.grid(row=0, column=1, sticky="w")
        ttk.Label(
            helicopter_line,
            text=(
                "Retail restores the original five-entry weapon-profile table. The barrel-to-spikes preset is "
                "PCSX2 confirmed. Disable explosive barrels is experimental. Disable every payload and route "
                "every attack to spike strips are bounded table-only research patches and require runtime testing."
            ),
            foreground="#8a3b00",
            justify="left",
            wraplength=820,
        ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))

        timer_line = ttk.LabelFrame(slus_options, text="Split-screen You're the Cop", padding=8)
        timer_line.grid(row=option_row, column=0, sticky="ew", pady=(8, 3))
        timer_line.columnconfigure(1, weight=1)
        ttk.Label(timer_line, text="Countdown timer:").grid(row=0, column=0, sticky="w", padx=(0, 8))
        self.bethecop_timer_combo = ttk.Combobox(
            timer_line,
            textvariable=self.bethecop_timer_var,
            values=list(self.bethecop_timer_choices),
            state="readonly",
            width=32,
        )
        self.bethecop_timer_combo.grid(row=0, column=1, sticky="w")
        ttk.Label(
            timer_line,
            text=(
                "Retail keeps the track-dependent original countdown. The 30, 60, and 90 minute presets "
                "replace only the timer's starting value; damage, arrests, and pursuit rules are unchanged. "
                "The presets are experimental until verified in a full split-screen match."
            ),
            foreground="#8a3b00",
            justify="left",
            wraplength=820,
        ).grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))

        slus_status_box = ttk.LabelFrame(game_patch_tab, text="Current SLUS patch status", padding=6)
        slus_status_box.grid(row=2, column=0, sticky="nsew", pady=(8, 0))
        slus_status_box.columnconfigure(0, weight=1)
        slus_status_box.rowconfigure(1, weight=1)
        self.slus_status_var = tk.StringVar(value="Run Extract ISO archives first, then analyze the executable.")
        ttk.Label(slus_status_box, textvariable=self.slus_status_var, wraplength=880, justify="left").grid(row=0, column=0, sticky="ew")
        self.slus_status_tree = ttk.Treeview(
            slus_status_box,
            columns=("patch", "status", "verification", "writes", "source"),
            show="headings",
            height=8,
        )
        for col, text, width in (
            ("patch", "Patch", 275),
            ("status", "Status", 100),
            ("verification", "Verification", 130),
            ("writes", "Writes", 65),
            ("source", "Source", 250),
        ):
            self.slus_status_tree.heading(col, text=text)
            self.slus_status_tree.column(col, width=width, anchor=("w" if col in {"patch", "source"} else "center"), stretch=(col in {"patch", "source"}))
        self.slus_status_tree.grid(row=1, column=0, sticky="nsew", pady=(5, 0))
        slus_ybar = ttk.Scrollbar(slus_status_box, orient="vertical", command=self.slus_status_tree.yview)
        slus_ybar.grid(row=1, column=1, sticky="ns", pady=(5, 0))
        self.slus_status_tree.configure(yscrollcommand=slus_ybar.set)

        slus_actions = ttk.Frame(game_patch_tab)
        slus_actions.grid(row=3, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(slus_actions, text="Analyze", command=self.analyze_game_patches).pack(side="left")
        ttk.Button(slus_actions, text="Apply checked / remove unchecked", command=self.apply_game_patches).pack(side="left", padx=6)
        ttk.Button(slus_actions, text="Remove all supported game patches", command=self.remove_all_game_patches).pack(side="left")
        ttk.Button(slus_actions, text="Close", command=self.destroy).pack(side="right")

        developer_tab.columnconfigure(0, weight=1)
        developer_tab.rowconfigure(2, weight=1)
        developer_patch_box = ttk.LabelFrame(developer_tab, text="Confirmed developer-menu activation", padding=8)
        developer_patch_box.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        developer_patch_box.columnconfigure(0, weight=1)
        debug_group = SLUS_GAME_PATCH_GROUPS["developer_debug_menu"]
        ttk.Checkbutton(
            developer_patch_box,
            text=f"[{debug_group.verification_status}] {debug_group.label}",
            variable=self.slus_option_vars["developer_debug_menu"],
            command=lambda: self._on_slus_patch_toggle("developer_debug_menu"),
        ).grid(row=0, column=0, sticky="w")
        ttk.Label(
            developer_patch_box,
            text=(
                "PCSX2 confirmed: this bypasses the actual parent Pause-menu production gate at 0x00170848 and "
                "opens the compiled DEBUG.not pretty page. Retired v0.12.46 and v0.12.47 writes are cleaned "
                "automatically because those versions targeted same-named rows inside DebugPauseMenu."
            ),
            foreground="#8a3b00",
            justify="left",
            wraplength=900,
        ).grid(row=1, column=0, sticky="ew", padx=(24, 0), pady=(3, 0))
        developer_buttons = ttk.Frame(developer_patch_box)
        developer_buttons.grid(row=0, column=1, rowspan=2, sticky="ne", padx=(10, 0))
        ttk.Button(developer_buttons, text="Analyze SLUS", command=self.analyze_game_patches).pack(fill="x")
        ttk.Button(developer_buttons, text="Apply selected SLUS patches", command=self.apply_game_patches).pack(fill="x", pady=(5, 0))

        self._build_research_catalog_tab(
            developer_tab,
            SLUS_DEVELOPER_TOOLS,
            (
                "Compiled developer systems found in the clean SLUS and game assets. A row marked Patch available "
                "has a reversible manifest entry. Other rows explain the exact activation work still required; they "
                "are deliberately not fake checkboxes."
            ),
            "developer",
            start_row=1,
        )
        self._build_research_catalog_tab(
            hidden_eggs_tab,
            SLUS_HIDDEN_EASTER_EGGS,
            (
                "The SPCH1 dictionary defines 18 internal easterEggType cases. Their names are real, but the runtime "
                "dispatcher is not yet mapped. Select a row to see the required enable path and why strings alone are "
                "not enough to safely patch the executable."
            ),
            "hidden",
        )
        track_replay_tab.columnconfigure(0, weight=1)
        track_replay_tab.rowconfigure(2, weight=1)
        camera_patch_box = ttk.LabelFrame(track_replay_tab, text="Archived camera activation research", padding=8)
        camera_patch_box.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        camera_patch_box.columnconfigure(0, weight=1)
        ttk.Label(
            camera_patch_box,
            text=(
                "The forced developer-camera listener, Select camera-cycle test, and Debug-menu 'removed' row "
                "trigger produced no observable camera change in PCSX2. These experiments are no longer "
                "available as release patch options. Their byte definitions remain internal only so an older "
                "workspace can be recognized and restored to retail bytes. The independently confirmed L3 "
                "Reset Car patch remains available under Console SLUS Patches."
            ),
            foreground="#8a3b00",
            justify="left",
            wraplength=1000,
        ).grid(row=0, column=0, sticky="ew")

        self._build_research_catalog_tab(
            track_replay_tab,
            SLUS_TRACK_REPLAY_TOOLS,
            (
                "TrackRouteEditor, route markers, zone cameras, replay director events, demo tools and ghost-car code "
                "are compiled into the retail game, but no working camera-entry hook is currently known. All activation, "
                "writing, and recording features remain research-only until a new reversible path is proven in PCSX2."
            ),
            "track_replay",
            start_row=1,
        )

    def _build_research_catalog_tab(
        self,
        parent,
        features: Sequence[SlusResearchFeature],
        intro: str,
        catalog_name: str,
        *,
        start_row: int = 0,
    ) -> None:
        parent.columnconfigure(0, weight=1)
        parent.rowconfigure(start_row + 1, weight=1)
        ttk.Label(parent, text=intro, justify="left", wraplength=1040).grid(
            row=start_row, column=0, sticky="ew", pady=(0, 7)
        )

        frame = ttk.Frame(parent)
        frame.grid(row=start_row + 1, column=0, sticky="nsew")
        frame.columnconfigure(0, weight=1)
        frame.rowconfigure(1, weight=1)

        filter_var = tk.StringVar()
        filter_row = ttk.Frame(frame)
        filter_row.grid(row=0, column=0, sticky="ew", pady=(0, 5))
        filter_row.columnconfigure(1, weight=1)
        ttk.Label(filter_row, text="Filter:").grid(row=0, column=0, sticky="w", padx=(0, 6))
        ttk.Entry(filter_row, textvariable=filter_var).grid(row=0, column=1, sticky="ew")

        tree_frame = ttk.Frame(frame)
        tree_frame.grid(row=1, column=0, sticky="nsew")
        tree_frame.columnconfigure(0, weight=1)
        tree_frame.rowconfigure(0, weight=1)
        tree = ttk.Treeview(
            tree_frame,
            columns=("feature", "status", "verification", "evidence", "risk"),
            show="headings",
            selectmode="browse",
            height=12,
        )
        for column, title, width in (
            ("feature", "Feature", 240),
            ("status", "Activation status", 175),
            ("verification", "Label", 95),
            ("evidence", "Strongest evidence", 420),
            ("risk", "Risk", 120),
        ):
            tree.heading(column, text=title)
            tree.column(column, width=width, minwidth=70, stretch=(column in {"feature", "evidence"}))
        tree.grid(row=0, column=0, sticky="nsew")
        ybar = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview)
        ybar.grid(row=0, column=1, sticky="ns")
        xbar = ttk.Scrollbar(tree_frame, orient="horizontal", command=tree.xview)
        xbar.grid(row=1, column=0, sticky="ew")
        tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)

        details_box = ttk.LabelFrame(frame, text="Selected feature — evidence and enable path", padding=6)
        details_box.grid(row=2, column=0, sticky="ew", pady=(8, 0))
        details_box.columnconfigure(0, weight=1)
        details = tk.Text(details_box, wrap="word", height=8)
        details.grid(row=0, column=0, sticky="ew")
        details_ybar = ttk.Scrollbar(details_box, orient="vertical", command=details.yview)
        details_ybar.grid(row=0, column=1, sticky="ns")
        details.configure(yscrollcommand=details_ybar.set)
        details.config(state="disabled")
        actions = ttk.Frame(details_box)
        actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(5, 0))
        ttk.Button(
            actions,
            text="Copy selected research details",
            command=lambda name=catalog_name: self._copy_research_details(name),
        ).pack(side="left")

        self.research_catalog_views[catalog_name] = {
            "features": tuple(features),
            "filter": filter_var,
            "tree": tree,
            "details": details,
        }
        filter_var.trace_add("write", lambda *_args, name=catalog_name: self._populate_research_catalog(name))
        tree.bind("<<TreeviewSelect>>", lambda _event, name=catalog_name: self._show_research_details(name))
        self._populate_research_catalog(catalog_name)

    @staticmethod
    def _research_feature_text(feature: SlusResearchFeature) -> str:
        enum_line = (
            f"\nDictionary position: {feature.enum_index + 1}\nLikely zero-based enum index: {feature.enum_index} (runtime numbering unconfirmed)"
            if feature.enum_index is not None else ""
        )
        patch_line = f"\nManifest patch key: {feature.patch_key}" if feature.patch_key else ""
        return (
            f"{feature.label}\n"
            f"Category: {feature.category}\n"
            f"Activation status: {feature.status}\n"
            f"Verification label: {feature.verification}\n"
            f"Evidence: {feature.evidence}\n"
            f"Risk: {feature.risk}"
            f"{enum_line}{patch_line}\n\n"
            f"How to enable safely:\n{feature.enable_path}\n\n"
            f"Research notes:\n{feature.notes}"
        )

    def _populate_research_catalog(self, catalog_name: str) -> None:
        view = self.research_catalog_views[catalog_name]
        tree = view["tree"]
        for item in tree.get_children(""):
            tree.delete(item)
        query = view["filter"].get().strip().lower()
        for feature in view["features"]:
            haystack = " ".join((
                feature.label, feature.category, feature.status, feature.verification,
                feature.evidence, feature.enable_path, feature.risk, feature.notes,
            )).lower()
            if query and query not in haystack:
                continue
            tree.insert(
                "", "end", iid=feature.key,
                values=(feature.label, feature.status, feature.verification, feature.evidence, feature.risk),
            )
        children = tree.get_children("")
        if children:
            tree.selection_set(children[0])
            tree.focus(children[0])
            self._show_research_details(catalog_name)
        else:
            details = view["details"]
            details.config(state="normal")
            details.delete("1.0", "end")
            details.insert("1.0", "No matching research entries.")
            details.config(state="disabled")

    def _selected_research_feature(self, catalog_name: str) -> Optional[SlusResearchFeature]:
        view = self.research_catalog_views[catalog_name]
        selected = view["tree"].selection()
        if not selected:
            return None
        selected_key = selected[0]
        return next((item for item in view["features"] if item.key == selected_key), None)

    def _show_research_details(self, catalog_name: str) -> None:
        view = self.research_catalog_views[catalog_name]
        feature = self._selected_research_feature(catalog_name)
        details = view["details"]
        details.config(state="normal")
        details.delete("1.0", "end")
        details.insert("1.0", self._research_feature_text(feature) if feature else "Select a feature.")
        details.config(state="disabled")

    def _copy_research_details(self, catalog_name: str) -> None:
        feature = self._selected_research_feature(catalog_name)
        if feature is None:
            messagebox.showwarning("No feature selected", "Select a research feature first.", parent=self)
            return
        self.clipboard_clear()
        self.clipboard_append(self._research_feature_text(feature))
        self.status_var.set(f"Copied research details: {feature.label}")

    def _on_slus_patch_toggle(self, selected_key: str) -> None:
        """Keep manifest-declared patch variants mutually exclusive in the UI."""
        var = self.slus_option_vars.get(selected_key)
        if var is None or not var.get():
            return
        group = SLUS_GAME_PATCH_GROUPS[selected_key]
        for other_key in group.conflicts:
            other_var = self.slus_option_vars.get(other_key)
            if other_var is not None:
                other_var.set(False)

    def _workspace_slus(self) -> Path:
        ws = self._workspace()
        slus = ws / "iso_archives" / "SLUS_203.62"
        if not slus.exists():
            raise RuntimeError("SLUS_203.62 was not found. Run Extract ISO archives first.")
        return slus

    def analyze_game_patches(self) -> None:
        try:
            slus = self._workspace_slus()
            results = analyze_slus_game_groups(slus)
            for item in self.slus_status_tree.get_children(""):
                self.slus_status_tree.delete(item)
            for key in PUBLIC_SLUS_GAME_PATCH_ORDER:
                group = SLUS_GAME_PATCH_GROUPS[key]
                if group.variant_family:
                    continue
                result = results[key]
                self.slus_status_tree.insert(
                    "", "end", iid=key,
                    values=(group.label, result["status"], group.verification_status, len(group.operations), group.source),
                )
                if result["status"] == "Applied":
                    self.slus_option_vars[key].set(True)
                elif result["status"] == "Not applied":
                    self.slus_option_vars[key].set(False)

            helicopter_keys = SLUS_GAME_PATCH_VARIANT_FAMILIES.get("helicopter_payload", ())
            applied_helicopter_keys = [key for key in helicopter_keys if results[key]["status"] == "Applied"]
            if len(applied_helicopter_keys) == 1:
                helicopter_key = applied_helicopter_keys[0]
                helicopter_group = SLUS_GAME_PATCH_GROUPS[helicopter_key]
                helicopter_status = helicopter_group.variant_label
                helicopter_verification = helicopter_group.verification_status
                helicopter_writes = len(helicopter_group.operations)
                self.helicopter_payload_var.set(self.helicopter_payload_display_by_key[helicopter_key])
            elif not applied_helicopter_keys and all(results[key]["status"] == "Not applied" for key in helicopter_keys):
                helicopter_status = "Retail"
                helicopter_verification = "Retail"
                helicopter_writes = 0
                self.helicopter_payload_var.set("Retail")
            else:
                helicopter_status = "Conflict"
                helicopter_verification = "Inspect bytes"
                helicopter_writes = "-"
            self.slus_status_tree.insert(
                "", "end", iid="variant_helicopter_payload",
                values=("Helicopter payload preset", helicopter_status, helicopter_verification, helicopter_writes, "Mod Suite SLUS research"),
            )

            timer_keys = SLUS_GAME_PATCH_VARIANT_FAMILIES.get("bethecop_timer", ())
            applied_timer_keys = [key for key in timer_keys if results[key]["status"] == "Applied"]
            if len(applied_timer_keys) == 1:
                timer_key = applied_timer_keys[0]
                timer_group = SLUS_GAME_PATCH_GROUPS[timer_key]
                timer_status = timer_group.variant_label
                timer_verification = timer_group.verification_status
                self.bethecop_timer_var.set(self.bethecop_timer_display_by_key[timer_key])
            elif not applied_timer_keys and all(results[key]["status"] == "Not applied" for key in timer_keys):
                timer_status = "Retail"
                timer_verification = "Retail"
                self.bethecop_timer_var.set("Retail")
            else:
                timer_status = "Conflict"
                timer_verification = "Inspect bytes"
            self.slus_status_tree.insert(
                "", "end", iid="variant_bethecop_timer",
                values=("Split-screen You're the Cop timer", timer_status, timer_verification, 1, "Mod Suite SLUS research"),
            )
            self.slus_status_var.set(
                f"SLUS_203.62: {slus}\n"
                "Checked options are permanently embedded in the executable when you apply and then use Create ISO."
            )
        except Exception as exc:
            self.slus_status_var.set(str(exc))

    def apply_game_patches(self) -> None:
        selected = [key for key, var in self.slus_option_vars.items() if var.get()]
        helicopter_key = self.helicopter_payload_choices.get(self.helicopter_payload_var.get())
        if helicopter_key:
            selected.append(helicopter_key)
        timer_key = self.bethecop_timer_choices.get(self.bethecop_timer_var.get())
        if timer_key:
            selected.append(timer_key)
        resolved = resolve_slus_game_dependencies(selected)
        for key in resolved:
            var = self.slus_option_vars.get(key)
            if var is not None:
                var.set(True)
        selected_labels = [
            f"[{SLUS_GAME_PATCH_GROUPS[key].verification_status}] {SLUS_GAME_PATCH_GROUPS[key].label}"
            for key in resolved
        ]
        verification_warning = ""
        unverified = [
            SLUS_GAME_PATCH_GROUPS[key].label
            for key in resolved
            if SLUS_GAME_PATCH_GROUPS[key].verification_status in {"Research", "Experimental"}
        ]
        if unverified:
            verification_warning = (
                "\n\nUnverified runtime behavior selected: " + ", ".join(unverified) +
                ". Keep a clean ISO and test each behavior independently."
            )
        fps_warning = ""
        if "fps_60" in resolved:
            fps_warning = (
                "\n\n60 FPS warning: the code will be embedded in the disc, but original PS2 hardware may not sustain 60 FPS. "
                "PCSX2 normally needs about 130% EE cycle rate for this patch."
            )
        prompt = (
            "Synchronize the permanent SLUS patches with the checked options?\n\n"
            "Checked patches will be installed. Unchecked supported patches will be removed. "
            "The separate traffic-car executable patch uses different offsets and will be preserved.\n\n"
            f"Selected: {', '.join(selected_labels) if selected_labels else '(none)'}"
            + verification_warning
            + fps_warning
        )
        if not messagebox.askyesno("Apply permanent SLUS patches", prompt, parent=self):
            return
        try:
            ws = self._workspace()
            slus = self._workspace_slus()
            result = sync_slus_patches(
                slus,
                resolved,
                report_dir=ws / "build" / "GAME_PATCHES",
                log=self.log,
            )
            if self.on_applied:
                self.on_applied()
            self.analyze_game_patches()
            messagebox.showinfo(
                "SLUS patches synchronized",
                f"Executable bytes changed this run: {result.changed_bytes}\n\n"
                f"Report:\n{result.report_path}\n\n"
                "Next: Create ISO. Confirm SLUS_203.62 appears as PASS in the ISO report.",
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror("SLUS patch failed", str(exc), parent=self)

    def remove_all_game_patches(self) -> None:
        if not messagebox.askyesno(
            "Remove supported game patches",
            "Remove all supported widescreen, FPS, nitrous, catchup, controls, save-prompt, Developer Debug Menu, L3 Reset Car, helicopter payload preset, and You're the Cop timer patches from SLUS_203.62?\n\n"
            "This preserves the separate traffic-car executable patch.",
            parent=self,
        ):
            return
        try:
            ws = self._workspace()
            result = sync_slus_patches(
                self._workspace_slus(),
                [],
                report_dir=ws / "build" / "GAME_PATCHES",
                log=self.log,
            )
            if self.on_applied:
                self.on_applied()
            self.analyze_game_patches()
            messagebox.showinfo(
                "Game patches removed",
                f"Executable bytes changed this run: {result.changed_bytes}",
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror("Removal failed", str(exc), parent=self)

    def _populate_cheats(self) -> None:
        for item in self.cheat_tree.get_children(""):
            self.cheat_tree.delete(item)
        q = self.cheat_filter.get().strip().lower()
        for idx, (effect, code) in enumerate(CHEAT_CODES):
            if q and q not in (effect + " " + code).lower():
                continue
            self.cheat_tree.insert("", "end", iid=str(idx), values=(effect, code))

    def copy_cheat(self) -> None:
        selected = self.cheat_tree.selection()
        if not selected:
            messagebox.showwarning("No cheat selected", "Select a cheat code first.", parent=self)
            return
        values = self.cheat_tree.item(selected[0], "values")
        if len(values) >= 2:
            self.clipboard_clear()
            self.clipboard_append(values[1])
            self.status_var.set(f"Copied: {values[0]}")

    def analyze(self) -> None:
        try:
            ws = self._workspace()
            globalb, globalb_lzc, slus = find_workspace_files(ws)
            bun_data = globalb.read_bytes()
            lzc_data = decompress_lzc_bytes(globalb_lzc.read_bytes())
            for item in self.status_tree.get_children(""):
                self.status_tree.delete(item)
            for key, (label, _note) in OPTION_INFO.items():
                if key == "slus_runtime":
                    result = analyze_slus(slus.read_bytes()) if slus else {
                        "status": "Missing", "stock": 0, "patched": 0, "conflict": 1
                    }
                    values = (label, result["status"], result["stock"], result["patched"], result["conflict"])
                else:
                    bun_result = analyze_globalb_group(bun_data, key)
                    lzc_result = analyze_globalb_group(lzc_data, key)
                    status = (
                        bun_result["status"]
                        if bun_result["status"] == lzc_result["status"]
                        else f"{bun_result['status']} / {lzc_result['status']}"
                    )
                    values = (
                        label,
                        status,
                        f"{bun_result['stock']}/{lzc_result['stock']}",
                        f"{bun_result['patched']}/{lzc_result['patched']}",
                        f"{bun_result['conflict']}/{lzc_result['conflict']}",
                    )
                self.status_tree.insert("", "end", iid=key, text=label, values=values)
            pair_status = "BUN and LZC match" if bun_data == lzc_data else "WARNING: BUN and LZC differ"
            self.status_var.set(f"{ws.name}   •   {pair_status}   •   Executable: {result['status']}")
        except Exception as exc:
            self.status_var.set(str(exc))

    def apply(self) -> None:
        selected = [key for key, var in self.option_vars.items() if var.get()]
        if not selected:
            messagebox.showwarning("Nothing selected", "Select at least one patch option.", parent=self)
            return
        if "traffic_core" in selected and "slus_runtime" not in selected:
            self.option_vars["slus_runtime"].set(True)
            selected.append("slus_runtime")
        warning = (
            "Apply the selected traffic/unlock patches to the active workspace?\n\n"
            "Matching semantic fields will be patched in both GLOBALB.BUN and GLOBALB.LZC. "
            "The required SLUS executable patch is automatically included with the playable-traffic core.\n\n"
            "Dedicated .traffic_patch.bak backups will be created. "
            "The executable patch disables visible car deformation."
        )
        if not messagebox.askyesno("Apply traffic patches", warning, parent=self):
            return
        try:
            result = apply_selected_options(self._write_target(), selected, self.log)
            if self.on_applied:
                self.on_applied()
            self.analyze()
            messagebox.showinfo(
                "Workspace patched • Save ISO next",
                f"GLOBALB.BUN bytes changed: {result.globalb_changed_bytes}\n"
                f"GLOBALB.LZC unpacked bytes changed: {result.globalb_lzc_changed_bytes}\n"
                f"SLUS bytes changed: {result.slus_changed_bytes}\n\n"
                f"Report:\n{result.report_path}\n\n"
                "Close this window, stop PCSX2 and press Ctrl+S (Save ISO). "
                "The patch is already saved in the workspace. No extra Car data sync is needed.",
                parent=self,
            )
        except Exception as exc:
            messagebox.showerror("Patch failed", str(exc), parent=self)

    def restore(self) -> None:
        if not messagebox.askyesno(
            "Restore pre-patch files",
            "Restore GLOBALB.BUN, GLOBALB.LZC, and SLUS_203.62 from their dedicated .traffic_patch.bak files?",
            parent=self,
        ):
            return
        try:
            restored = restore_traffic_backups(self._write_target(), self.log)
            if self.on_applied:
                self.on_applied()
            self.analyze()
            messagebox.showinfo("Restored", "Restored:\n" + "\n".join(str(p) for p in restored), parent=self)
        except Exception as exc:
            messagebox.showerror("Restore failed", str(exc), parent=self)


__all__ = [
    "TrafficUnlockerDialog",
    "apply_selected_options",
    "restore_traffic_backups",
    "analyze_globalb_group",
    "analyze_slus",
    "find_workspace_files",
    "CHEAT_CODES",
]
