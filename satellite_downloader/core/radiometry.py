"""One reflectance scale for Sentinel-2 L2A, whatever the processing baseline.

Since processing baseline 04.00 ESA adds 1000 to the surface reflectance values.
The acquisition date does not settle it: scenes from before 2022 also exist
reprocessed with baseline 05.x. Some catalogues have already removed the offset,
some have not, and their metadata does not tell which: Earth Search states
``offset: -0.1`` for ``sentinel-2-l2a`` although its pixels are already corrected.
``OFFSET_IN_PIXELS`` therefore lists the collections whose pixels were measured
to carry it (same acquisitions compared across catalogues, December 2026).

Files are written so that reflectance = DN / 10000 for every scene.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

from osgeo import gdal

from .catalog import Collection

S2_OFFSET = -1000
_FIRST_BASELINE_WITH_OFFSET = (4, 0)

# (provider, collection id); any other collection is never changed
OFFSET_IN_PIXELS = frozenset(
    {
        ("pc", "sentinel-2-l2a"),
        ("bdc", "S2_L2A-1"),
        ("earthsearch", "sentinel-2-c1-l2a"),
        ("earthsearch", "sentinel-2-pre-c1-l2a"),
        ("deafrica", "s2_l2a_c1"),
    }
)
# Not SCL, AOT, WVP or the 8-bit true-colour image: they carry no offset
_REFLECTANCE_ASSET = re.compile(
    r"B(0[1-9]|8A|11|12)|coastal|blue|green|red|rededge[123]|nir|nir0[89]|swir(16|22)"
)
_BASELINE_IN_NAME = re.compile(r"_N(\d{2})(\d{2})_")  # S2A_MSIL2A_..._N0511_R108_...

# 0 is nodata and 65535 saturation; both stay. Reflectance at or below zero
# becomes 1, so dark pixels do not turn into nodata.
_LUT = f"0:0,1:1,{1 - S2_OFFSET}:1,65534:{65534 + S2_OFFSET},65535:65535"


def applies_to(collection: Collection, asset: str) -> bool:
    """Whether values of ``asset`` may carry the Sentinel-2 offset."""
    return (
        collection.provider,
        collection.collection_id,
    ) in OFFSET_IN_PIXELS and _REFLECTANCE_ASSET.fullmatch(asset) is not None


def baseline(item: dict) -> str | None:
    """Processing baseline such as "05.11", None if the item does not reveal it."""
    stated = item["properties"].get("s2:processing_baseline")
    if stated and re.fullmatch(r"\d+\.\d+", str(stated)):
        return str(stated)
    names = [item["id"], *(a.get("href", "") for a in item["assets"].values())]
    for name in names:
        match = _BASELINE_IN_NAME.search(name)
        if match:
            return f"{match[1]}.{match[2]}"
    return None


def offset(item: dict) -> int | None:
    """What to add to the scene's values, None if the baseline is unknown."""
    stated = baseline(item)
    if stated is None:
        return None
    major, minor = stated.split(".")
    return S2_OFFSET if (int(major), int(minor)) >= _FIRST_BASELINE_WITH_OFFSET else 0


def without_offset(source: str) -> str:
    """GDAL source (inline VRT) reading ``source`` with the offset removed.

    The shift happens before resampling, so scenes of different baselines can
    share a mosaic. A band offset in the header is reset as well; QGIS would
    otherwise subtract it a second time.
    """
    ds = gdal.Translate("", source, format="VRT")
    root = ET.fromstring(ds.GetMetadata("xml:VRT")[0])  # noqa: S314 (made by GDAL)
    ds = None
    for band in root.iter("VRTRasterBand"):
        for tag in band.findall("Offset"):
            tag.text = "0"
        for simple in band.findall("SimpleSource"):
            simple.tag = "ComplexSource"
            name = simple.find("SourceFilename")
            if name is not None:
                name.set("relativeToVRT", "0")
                name.text = source
            ET.SubElement(simple, "LUT").text = _LUT
    return ET.tostring(root, encoding="unicode")
