"""Zero-dependency stdlib Android APK binary version reader for A3MELY.

Safe to import in both the production bot AND bare GitHub Actions runners (no third-party packages).
Reads `android:versionCode` directly from compiled binary `AndroidManifest.xml` (AXML) inside an `.apk`.
"""
from __future__ import annotations

import struct
import zipfile
from pathlib import Path


def read_apk_version_code(apk_path: Path) -> int:
    """Read android:versionCode directly from binary AndroidManifest.xml inside an APK."""
    try:
        with zipfile.ZipFile(apk_path, "r") as zf:
            axml = zf.read("AndroidManifest.xml")
    except Exception:
        return 0
    if len(axml) < 8:
        return 0
    res_type, hdr_size, _ = struct.unpack_from("<HHI", axml, 0)
    if res_type != 0x0003:
        return 0

    pos = hdr_size
    version_code_idx = -1
    n = len(axml)
    while pos + 8 <= n:
        c_type, c_hdr, c_size = struct.unpack_from("<HHI", axml, pos)
        if c_size < 8 or pos + c_size > n:
            break
        if c_type == 0x0180:  # RES_XML_RESOURCE_MAP_TYPE
            count = (c_size - c_hdr) // 4
            for i in range(count):
                rid = struct.unpack_from("<I", axml, pos + c_hdr + i * 4)[0]
                if rid == 0x0101021B:  # android:attr/versionCode
                    version_code_idx = i
                    break
        elif c_type == 0x0102 and version_code_idx >= 0:  # RES_XML_START_ELEMENT_TYPE
            body = pos + c_hdr
            if body + 20 <= pos + c_size:
                _, _, attr_start, attr_size, attr_count = struct.unpack_from("<IIHHH", axml, body)
                if attr_size >= 20:
                    a_base = body + attr_start
                    for k in range(attr_count):
                        a_off = a_base + k * attr_size
                        if a_off + 20 > pos + c_size:
                            break
                        _, a_name, _, _, _, v_type, v_data = struct.unpack_from("<IIIHBBI", axml, a_off)
                        if a_name == version_code_idx and v_type in (0x10, 0x11) and v_data > 0:
                            return int(v_data)
        pos += c_size
    return 0
