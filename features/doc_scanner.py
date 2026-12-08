"""Real CamScanner-style Document Scanner (100% local, 0 API).
Uses OpenCV 4-point paper contour detection + perspective warp (auto-crops desk/edges)
+ Magic Color local illumination division (removes shadows while keeping crisp color & ink)."""
import asyncio
import io
import json
import logging
import os
import re
from aiogram import Bot
from aiogram.types import BufferedInputFile
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from core.db import record_local_brain_hit
from features.format_converter import get_user_photo

_SCAN_KEYWORDS = (
    "اسكانر",
    "سكانر",
    "سكان",
    "اعملها سكان",
    "اعملها اسكانر",
    "نضف الورقة",
    "نضف الورقه",
    "نظف الورقة",
    "camscanner",
    "scan",
)


def is_scan_request(text: str) -> bool:
    t = (text or "").strip().lower()
    return any(kw in t for kw in _SCAN_KEYWORDS)


def _order_points(pts):
    import numpy as np

    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    return rect


def _four_point_warp(image, pts):
    import cv2
    import numpy as np

    rect = _order_points(pts)
    (tl, tr, br, bl) = rect
    w_a = np.linalg.norm(br - bl)
    w_b = np.linalg.norm(tr - tl)
    max_w = max(int(w_a), int(w_b))
    h_a = np.linalg.norm(tr - br)
    h_b = np.linalg.norm(tl - bl)
    max_h = max(int(h_a), int(h_b))
    if max_w < 150 or max_h < 150:
        return image
    dst = np.array([[0, 0], [max_w - 1, 0], [max_w - 1, max_h - 1], [0, max_h - 1]], dtype="float32")
    m = cv2.getPerspectiveTransform(rect, dst)
    return cv2.warpPerspective(image, m, (max_w, max_h))


def _auto_crop_paper_cv2(img_bgr):
    """Detect the largest bright paper quadrilateral and perspective-crop out background clutter."""
    import cv2
    import numpy as np

    h, w = img_bgr.shape[:2]
    scale = 800.0 / max(h, w) if max(h, w) > 800 else 1.0
    small = cv2.resize(img_bgr, (int(w * scale), int(h * scale)))
    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)

    # Paper is bright AND low-saturation (separates white paper from both dark desks and colorful fabrics)
    hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
    paper_mask = cv2.inRange(hsv, np.array([0, 0, 115]), np.array([180, 55, 255]))
    paper_mask = cv2.morphologyEx(paper_mask, cv2.MORPH_CLOSE, np.ones((11, 11), np.uint8))
    paper_mask = cv2.morphologyEx(paper_mask, cv2.MORPH_OPEN, np.ones((7, 7), np.uint8))

    best_quad = None
    min_area = small.shape[0] * small.shape[1] * 0.20

    for mask in (
        paper_mask,
        cv2.dilate(cv2.Canny(blur, 40, 140), np.ones((3, 3), np.uint8), iterations=1),
    ):
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in sorted(cnts, key=cv2.contourArea, reverse=True)[:5]:
            area = cv2.contourArea(c)
            if area < min_area:
                continue
            peri = cv2.arcLength(c, True)
            approx = cv2.approxPolyDP(c, 0.03 * peri, True)
            if len(approx) == 4:
                best_quad = approx.reshape(4, 2).astype("float32") / scale
                break
        if best_quad is not None:
            break

    if best_quad is not None:
        return _four_point_warp(img_bgr, best_quad)

    # Fallback: tight bounding box of the largest low-saturation paper contour
    cnts, _ = cv2.findContours(paper_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if cnts:
        c = max(cnts, key=cv2.contourArea)
        if cv2.contourArea(c) >= min_area:
            x, y, bw, bh = cv2.boundingRect(c)
            x1, y1 = int(x / scale), int(y / scale)
            x2, y2 = int((x + bw) / scale), int((y + bh) / scale)
            return img_bgr[y1:y2, x1:x2]
    return img_bgr


_docaligner_model = None


def _get_docaligner():
    global _docaligner_model
    if _docaligner_model is None:
        from docaligner import DocAligner, ModelType

        _docaligner_model = DocAligner(model_type=ModelType.heatmap)
    return _docaligner_model


def _crop_with_docaligner_cv2(img_bgr):
    """Use pretrained DocAligner ONNX neural network to detect exact 4 paper corners & warp.
    Adds temporary padding around edges so pages touching the photo frame are still detected."""
    import cv2

    try:
        model = _get_docaligner()
        pad = max(40, min(img_bgr.shape[:2]) // 12)
        padded = cv2.copyMakeBorder(img_bgr, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(0, 0, 0))
        polygon = model(img=padded, do_center_crop=False)
        if polygon is not None and len(polygon) == 4:
            pts = polygon.astype("float32") - pad
            pts[:, 0] = pts[:, 0].clip(0, img_bgr.shape[1] - 1)
            pts[:, 1] = pts[:, 1].clip(0, img_bgr.shape[0] - 1)
            return _four_point_warp(img_bgr, pts)
    except Exception:
        logging.exception("DocAligner corner detection failed; falling back to OpenCV")
    return _auto_crop_paper_cv2(img_bgr)


def _magic_color_enhance_cv2(img_bgr):
    """CamScanner 'Enhance + Details 100' in LAB space: preserves faint margins/lines,
    removes shadows on L channel ONLY, and deepens ink strokes with CLAHE + unsharp mask."""
    import cv2
    import numpy as np

    lab = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)

    # Smooth illumination estimate on Luminance (L) ONLY
    k = max(35, (min(img_bgr.shape[:2]) // 16) | 1)
    bg = cv2.GaussianBlur(l_ch, (k, k), 0)
    l_norm = cv2.divide(l_ch, bg, scale=255)

    # CLAHE local contrast boost brings out faint printed lines & light ink ('Details 100')
    clahe = cv2.createCLAHE(clipLimit=2.6, tileGridSize=(8, 8))
    l_det = clahe.apply(l_norm)

    # Blend normalized L + CLAHE detail, then deepen ink while keeping faint headers visible
    l_mix = cv2.addWeighted(l_norm, 0.55, l_det, 0.45, 0)
    l_f = l_mix.astype(np.float32) / 255.0
    l_f = np.clip((l_f - 0.08) / 0.87, 0.0, 1.0)  # Only >0.95 becomes pure white -> keeps pink margins!
    l_f = np.power(l_f, 1.65)  # Crisp jet-black handwriting
    l_clean = np.clip(l_f * 255.0, 0, 255).astype(np.uint8)

    # Neutralize tint ONLY on pure white background (>225) so pink/blue lines keep their true color
    white_weight = np.clip((l_clean.astype(np.float32) - 222.0) / 33.0, 0.0, 1.0)
    a_clean = np.clip(a_ch.astype(np.float32) * (1.0 - 0.8 * white_weight) + 128.0 * (0.8 * white_weight), 0, 255).astype(np.uint8)
    b_clean = np.clip(b_ch.astype(np.float32) * (1.0 - 0.8 * white_weight) + 128.0 * (0.8 * white_weight), 0, 255).astype(np.uint8)

    merged = cv2.cvtColor(cv2.merge([l_clean, a_clean, b_clean]), cv2.COLOR_LAB2BGR)
    blurred = cv2.GaussianBlur(merged, (0, 0), 0.9)
    return cv2.addWeighted(merged, 1.45, blurred, -0.45, 0)


def enhance_document_to_pdf_sync(raw_bytes: bytes) -> tuple[bytes, bytes]:
    """DocAligner ONNX 4-corner neural crop + locked-in CamScanner 'Enhance + Details 100' -> PDF."""
    pil_orig = ImageOps.exif_transpose(Image.open(io.BytesIO(raw_bytes))).convert("RGB")
    try:
        import cv2
        import numpy as np

        bgr = cv2.cvtColor(np.array(pil_orig), cv2.COLOR_RGB2BGR)
        cropped = _crop_with_docaligner_cv2(bgr)
        enhanced = _magic_color_enhance_cv2(cropped)
        rgb = Image.fromarray(cv2.cvtColor(enhanced, cv2.COLOR_BGR2RGB))
    except Exception:
        gray = pil_orig.convert("L")
        rgb = ImageOps.autocontrast(gray, cutoff=1).convert("RGB")
        rgb = ImageEnhance.Sharpness(rgb).enhance(1.5)

    jpg_buf = io.BytesIO()
    rgb.save(jpg_buf, format="JPEG", quality=92, optimize=True)

    pdf_buf = io.BytesIO()
    rgb.save(pdf_buf, format="PDF", resolution=150.0)
    return jpg_buf.getvalue(), pdf_buf.getvalue()


async def scan_and_send_photo_bytes(bot: Bot, chat_id: int, raw_bytes: bytes) -> bool:
    """Enhance a photographed document locally and send print-ready PDF."""
    try:
        _, pdf_bytes = await asyncio.to_thread(enhance_document_to_pdf_sync, raw_bytes)
        await bot.send_document(
            chat_id=chat_id,
            document=BufferedInputFile(pdf_bytes, filename="A3MELY_Scanned.pdf"),
            caption="📄 تم قص الزيادات ومسح المستند بجودة CamScanner (جاهز للطباعة) ✅",
        )
        return True
    except Exception:
        logging.exception("Local document scan failed")
        return False


async def try_local_doc_scan(bot: Bot | None, user_id: int, chat_id: int, norm: str, today_str: str) -> str | None:
    """Trigger local CamScanner on the user's last sent photo at 0 API."""
    if not is_scan_request(norm) or bot is None:
        return None
    file_id = get_user_photo(user_id)
    if not file_id:
        return "📸 ابعتلي صورة الورقة أو المستند الأول، واكتب عليها «اسكانر» وهقص الزيادات وأنضفهالك PDF!"

    await record_local_brain_hit(today_str)
    buf = io.BytesIO()
    await bot.download(file_id, destination=buf)
    ok = await scan_and_send_photo_bytes(bot, chat_id, buf.getvalue())
    return "__QR_SENT__" if ok else "⚠️ حصلت مشكلة أثناء مسح الصورة، جرب تبعتها تاني."
