import io
import math
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from config import BOT_DP_PATH, BOT_USERNAME, BRAND_NAME, BRAND_SUBTITLE

_WELCOME_GIF_CACHE: bytes | None = None


def _load_font(size: int, bold: bool = False):
    """Find a crisp TrueType font on Linux/Windows; fall back to Pillow>=10.1 scalable font."""
    candidates = (
        [
            "assets/font_bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "arialbd.ttf",
        ]
        if bold
        else [
            "assets/font_regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "arial.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def _make_radial_backdrop(W: int, H: int, cx: int, cy: int) -> Image.Image:
    """Rich obsidian velvet backdrop with warm champagne-gold radial halo behind the DP."""
    # Render at 1/4 size then upscale smoothly for instant speed and silky gradients
    sw, sh = W // 4, H // 4
    scx, scy = cx / 4.0, cy / 4.0
    img = Image.new("RGB", (sw, sh))
    px = img.load()
    max_d = math.hypot(sw, sh)
    for y in range(sh):
        for x in range(sw):
            # Subtle diagonal dark velvet base
            base_t = (x / sw) * 0.45 + (y / sh) * 0.55
            r = 8 + 10 * (1.0 - base_t)
            g = 9 + 9 * (1.0 - base_t)
            b = 14 + 12 * (1.0 - base_t)

            # Warm champagne-gold glow centered behind the rotating DP
            d = math.hypot(x - scx, y - scy) / (max_d * 0.42)
            if d < 1.0:
                glow = (1.0 - d) ** 2.1
                r += 78 * glow
                g += 58 * glow
                b += 26 * glow

            # Faint secondary glow behind the right-side typography
            d2 = math.hypot(x - sw * 0.72, y - sh * 0.48) / (max_d * 0.5)
            if d2 < 1.0:
                glow2 = (1.0 - d2) ** 2.4
                r += 24 * glow2
                g += 19 * glow2
                b += 10 * glow2

            px[x, y] = (
                int(min(255, max(0, r))),
                int(min(255, max(0, g))),
                int(min(255, max(0, b))),
            )
    return img.resize((W, H), Image.Resampling.BICUBIC)


def _make_monogram_avatar(name: str, size: int) -> Image.Image:
    """Luxury gold-rimmed metallic monogram medallion safe at ANY size (e.g. 24px badge to 240px DP)."""
    s = max(16, int(size))
    ss = s * 2
    avatar = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    draw = ImageDraw.Draw(avatar)
    draw.ellipse((0, 0, ss - 1, ss - 1), fill=(26, 20, 14, 255))
    pad1 = max(2, int(ss * 0.055))
    pad2 = max(pad1 + 3, int(ss * 0.115))
    w1 = max(2, int(ss * 0.03))
    w2 = max(1, int(ss * 0.015))
    if ss - pad1 - 1 > pad1:
        draw.ellipse((pad1, pad1, ss - pad1 - 1, ss - pad1 - 1), outline=(212, 175, 110, 225), width=w1)
    if ss - pad2 - 1 > pad2:
        draw.ellipse((pad2, pad2, ss - pad2 - 1, ss - pad2 - 1), outline=(245, 225, 178, 105), width=w2)
    initial = (name.strip() or "V")[0].upper()
    font = _load_font(max(10, int(ss * 0.46)), bold=True)
    bbox = draw.textbbox((0, 0), initial, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(
        ((ss - tw) / 2 - bbox[0], (ss - th) / 2 - bbox[1]),
        initial,
        font=font,
        fill=(245, 225, 178, 255),
    )
    return avatar.resize((s, s), Image.Resampling.LANCZOS)


def _circle_crop(img: Image.Image, size: int) -> Image.Image:
    """Crop any Telegram DP photo to a razor-sharp anti-aliased circle."""
    rgb = img.convert("RGB")
    w, h = rgb.size
    side = min(w, h)
    left = (w - side) // 2
    top = (h - side) // 2
    rgb = rgb.crop((left, top, left + side, top + side))

    # 2x supersampled mask for silky circular edge
    ss = size * 2
    rgb_hi = rgb.resize((ss, ss), Image.Resampling.LANCZOS)
    mask_hi = Image.new("L", (ss, ss), 0)
    ImageDraw.Draw(mask_hi).ellipse((2, 2, ss - 3, ss - 3), fill=255)
    mask = mask_hi.resize((size, size), Image.Resampling.LANCZOS)

    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(rgb_hi.resize((size, size), Image.Resampling.LANCZOS), (0, 0), mask)
    return out


def _draw_lux_frame(draw: ImageDraw.ImageDraw, W: int, H: int) -> None:
    gold = (212, 175, 110, 220)
    gold_soft = (212, 175, 110, 80)
    gold_bright = (247, 228, 184, 255)
    pad = 24
    draw.rounded_rectangle((pad, pad, W - pad, H - pad), radius=18, outline=gold_soft, width=2)
    draw.rounded_rectangle((pad + 7, pad + 7, W - pad - 7, H - pad - 7), radius=14, outline=(212, 175, 110, 42), width=1)
    arm = 32
    for cx, cy, sx, sy in (
        (pad, pad, 1, 1),
        (W - pad, pad, -1, 1),
        (pad, H - pad, 1, -1),
        (W - pad, H - pad, -1, -1),
    ):
        draw.line((cx, cy, cx + sx * arm, cy), fill=gold, width=3)
        draw.line((cx, cy, cx, cy + sy * arm), fill=gold, width=3)
        draw.ellipse((cx - 3, cy - 3, cx + 3, cy + 3), fill=gold_bright)


def _load_brand_dp(size: int) -> Image.Image:
    """Load Versora's official circular Identity DP (falls back cleanly to gold monogram)."""
    candidates = [
        Path(BOT_DP_PATH),
        Path("assets/versora_bot_dp.jpg"),
        Path("assets/versora_platinum_dp.jpg"),
    ]
    for path in candidates:
        if path.exists():
            try:
                raw = Image.open(path)
                return _circle_crop(raw, size)
            except Exception:
                continue
    return _make_monogram_avatar(BRAND_NAME or "V", size)


def _draw_identity_watermark(
    canvas: Image.Image,
    brand_dp: Image.Image,
    right_x: int,
    center_y: int,
    font,
) -> Image.Image:
    """Stamp a sleek obsidian pill with Versora's circular Identity DP + Bot Name & @username."""
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    bname = (BRAND_NAME or "VERSORA").upper()
    handle = f"{bname}  ·  @{(BOT_USERNAME or 'multivoxbot').lstrip('@')}"
    bb = draw.textbbox((0, 0), handle, font=font)
    tw = bb[2] - bb[0]
    th = bb[3] - bb[1]
    dp_d = brand_dp.size[0]
    pill_h = dp_d + 12
    pill_w = dp_d + 16 + tw + 22
    x2 = right_x
    x1 = x2 - pill_w
    y1 = center_y - pill_h // 2
    y2 = center_y + pill_h // 2

    draw.rounded_rectangle(
        (x1, y1, x2, y2),
        radius=pill_h // 2,
        fill=(12, 14, 20, 222),
        outline=(212, 175, 110, 155),
        width=2,
    )
    canvas = Image.alpha_composite(canvas, overlay)

    dp_x = x1 + 6
    dp_y = y1 + 6
    canvas.paste(brand_dp, (dp_x, dp_y), brand_dp)

    top = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    td = ImageDraw.Draw(top)
    td.ellipse((dp_x, dp_y, dp_x + dp_d, dp_y + dp_d), outline=(248, 229, 185, 240), width=2)
    td.text((dp_x + dp_d + 14, center_y - th // 2 - bb[1]), handle, font=font, fill=(248, 229, 185, 255))
    return Image.alpha_composite(canvas, top)


def build_rotating_dp_gif(
    full_name: str,
    user_id: int,
    dp_bytes: bytes | None = None,
    username: str | None = None,
) -> bytes:
    """Create an ultra-luxury HD 960x540 looping GIF with rotating user DP + official Versora Identity DP."""
    W, H = 960, 540
    DP_SIZE = 240
    DP_CX, DP_CY = 256, 266
    FRAMES = 30

    if dp_bytes:
        try:
            raw_img = Image.open(io.BytesIO(dp_bytes))
            base_dp = _circle_crop(raw_img, DP_SIZE)
        except Exception:
            base_dp = _make_monogram_avatar(full_name, DP_SIZE)
    else:
        base_dp = _make_monogram_avatar(full_name, DP_SIZE)

    brand_badge = _load_brand_dp(38)

    clean_name = (full_name.strip() or "VIP Member")[:22]
    name_size = 52 if len(clean_name) <= 13 else (44 if len(clean_name) <= 17 else 36)
    kicker_font = _load_font(20, bold=True)
    name_font = _load_font(name_size, bold=True)
    id_label_font = _load_font(20, bold=True)
    id_font = _load_font(28, bold=True)
    handle_font = _load_font(21, bold=False)
    tag_font = _load_font(18, bold=False)
    badge_font = _load_font(15, bold=True)

    backdrop_rgb = _make_radial_backdrop(W, H, DP_CX, DP_CY)
    aura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura)
    halo_r = DP_SIZE // 2 + 50
    ad.ellipse(
        (DP_CX - halo_r, DP_CY - halo_r, DP_CX + halo_r, DP_CY + halo_r),
        fill=(212, 175, 110, 68),
    )
    aura = aura.filter(ImageFilter.GaussianBlur(30))

    gold = (212, 175, 110, 255)
    gold_light = (248, 229, 185, 255)
    gold_dim = (212, 175, 110, 110)
    ivory = (250, 246, 238, 255)
    muted = (205, 198, 186, 232)

    handle_text = f"@{username.lstrip('@')}" if username else "Verified Telegram Member"
    frames: list[Image.Image] = []

    for i in range(FRAMES):
        t = i / FRAMES
        angle = 360.0 * t
        rad = math.radians(angle)

        base = backdrop_rgb.convert("RGBA")
        base = Image.alpha_composite(base, aura)

        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        _draw_lux_frame(draw, W, H)

        # Diagonal soft light sweep across the card
        sweep_x = int(-260 + (W + 520) * ((t * 1.1) % 1.0))
        sweep_poly = [
            (sweep_x, 0),
            (sweep_x + 130, 0),
            (sweep_x - 140, H),
            (sweep_x - 270, H),
        ]
        draw.polygon(sweep_poly, fill=(248, 229, 185, 16))

        # Drifting champagne gold bokeh sparkles
        for k in range(26):
            px = int((k * 71 + i * 5) % (W - 70) + 35)
            py = int(((k * 43) - i * 11) % (H - 70) + 35)
            rr = 2 if k % 3 == 0 else 1
            alpha = int(75 + 140 * abs(math.sin(rad + k * 0.9)))
            draw.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(248, 225, 175, alpha))

        # Outer & inner counter-rotating metallic orbital arcs
        outer_r = DP_SIZE // 2 + 36
        draw.ellipse((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), outline=(212, 175, 110, 56), width=2)
        draw.arc((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), start=angle, end=angle + 118, fill=gold_light, width=6)
        draw.arc((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), start=angle + 180, end=angle + 298, fill=gold, width=6)

        mid_r = DP_SIZE // 2 + 20
        draw.arc((DP_CX - mid_r, DP_CY - mid_r, DP_CX + mid_r, DP_CY + mid_r), start=-angle * 2, end=-angle * 2 + 215, fill=gold_dim, width=3)

        for offset in (0.0, math.pi):
            ox = DP_CX + math.cos(rad + offset) * outer_r
            oy = DP_CY + math.sin(rad + offset) * outer_r
            draw.ellipse((ox - 10, oy - 10, ox + 10, oy + 10), fill=(248, 229, 185, 78))
            draw.ellipse((ox - 5, oy - 5, ox + 5, oy + 5), fill=gold_light)

        disc_r = DP_SIZE // 2 + 6
        draw.ellipse((DP_CX - disc_r, DP_CY - disc_r, DP_CX + disc_r, DP_CY + disc_r), fill=(15, 16, 22, 255), outline=gold, width=5)

        frame = Image.alpha_composite(base, overlay)

        # Smoothly rotate circular user DP cleanly via alpha_composite (ZERO green square!)
        dp_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        rotated_dp = base_dp.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False)
        dp_layer.paste(rotated_dp, (DP_CX - DP_SIZE // 2, DP_CY - DP_SIZE // 2))
        frame = Image.alpha_composite(frame, dp_layer)

        top_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        td = ImageDraw.Draw(top_layer)
        bezel_r = DP_SIZE // 2 + 2
        td.ellipse((DP_CX - bezel_r, DP_CY - bezel_r, DP_CX + bezel_r, DP_CY + bezel_r), outline=gold_light, width=3)

        td.line((438, 108, 438, H - 122), fill=(212, 175, 110, 88), width=2)

        rx = 478
        td.text((rx, 104), f"{BRAND_NAME.upper()}  ·  VIP MEMBER CARD", font=kicker_font, fill=gold)
        td.line((rx, 140, W - 58, 140), fill=gold_dim, width=2)

        td.text((rx, 166), clean_name, font=name_font, fill=ivory)
        td.text((rx, 232), handle_text, font=handle_font, fill=muted)

        pill_y = 282
        pill_h = 62
        td.rounded_rectangle(
            (rx, pill_y, W - 58, pill_y + pill_h),
            radius=12,
            fill=(20, 22, 30, 238),
            outline=(212, 175, 110, 165),
            width=2,
        )
        td.text((rx + 20, pill_y + 18), "ID", font=id_label_font, fill=gold)
        td.line((rx + 56, pill_y + 14, rx + 56, pill_y + pill_h - 14), fill=gold_dim, width=2)
        td.text((rx + 74, pill_y + 14), str(user_id), font=id_font, fill=gold_light)

        td.text((rx, 372), "No Ads · Dedicated Updates Only", font=tag_font, fill=muted)

        frame = Image.alpha_composite(frame, top_layer)

        # Stamp official Versora Identity DP + @multivoxbot pill
        frame = _draw_identity_watermark(frame, brand_badge, W - 54, H - 64, badge_font)

        # CRITICAL: Always convert RGBA -> opaque RGB BEFORE GIF quantization (eliminates green/blue boxes!)
        frames.append(frame.convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=70,
        loop=0,
        optimize=True,
    )
    return buf.getvalue()


def build_thanks_gif() -> bytes:
    """Ultra-luxury HD 960x540 animated Thanks GIF with Versora's official Identity DP emblem."""
    W, H = 960, 540
    FRAMES = 28
    DP_SIZE = 114
    DP_CX, DP_CY = W // 2, 128

    brand_dp = _load_brand_dp(DP_SIZE)
    kicker_font = _load_font(19, bold=True)
    main_font = _load_font(48, bold=True)
    brand_font = _load_font(56, bold=True)
    sig_font = _load_font(16, bold=True)

    gold = (212, 175, 110, 255)
    gold_light = (248, 229, 185, 255)

    backdrop_rgb = _make_radial_backdrop(W, H, DP_CX, DP_CY + 40)
    aura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura)
    ad.ellipse((DP_CX - 102, DP_CY - 102, DP_CX + 102, DP_CY + 102), fill=(212, 175, 110, 74))
    aura = aura.filter(ImageFilter.GaussianBlur(26))

    frames: list[Image.Image] = []
    line1 = "THANKS FOR USING"
    line2 = f"{BRAND_NAME.upper()} BOT"
    sig = f"OFFICIAL  ·  @{(BOT_USERNAME or 'multivoxbot').lstrip('@')}"

    for i in range(FRAMES):
        t = i / FRAMES
        angle = 360.0 * t
        rad = math.radians(angle)
        base = backdrop_rgb.convert("RGBA")
        base = Image.alpha_composite(base, aura)
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        _draw_lux_frame(draw, W, H)

        # Orbiting rings around the centered Versora Identity DP
        orbit_r = DP_SIZE // 2 + 16
        draw.ellipse((DP_CX - orbit_r, DP_CY - orbit_r, DP_CX + orbit_r, DP_CY + orbit_r), outline=(212, 175, 110, 62), width=2)
        draw.arc((DP_CX - orbit_r, DP_CY - orbit_r, DP_CX + orbit_r, DP_CY + orbit_r), start=angle, end=angle + 115, fill=gold_light, width=4)
        draw.arc((DP_CX - orbit_r, DP_CY - orbit_r, DP_CX + orbit_r, DP_CY + orbit_r), start=angle + 180, end=angle + 295, fill=gold, width=4)

        for offset in (0.0, math.pi):
            ox = DP_CX + math.cos(rad + offset) * orbit_r
            oy = DP_CY + math.sin(rad + offset) * orbit_r
            draw.ellipse((ox - 4, oy - 4, ox + 4, oy + 4), fill=gold_light)

        half_w = int(250 + 38 * math.sin(rad))
        draw.line((W // 2 - half_w, 252, W // 2 + half_w, 252), fill=gold, width=2)
        draw.line((W // 2 - half_w, 424, W // 2 + half_w, 424), fill=gold, width=2)

        # Soft diagonal sheen sweep
        sweep_x = int(-240 + (W + 480) * ((t * 1.1) % 1.0))
        draw.polygon(
            [(sweep_x, 0), (sweep_x + 110, 0), (sweep_x - 130, H), (sweep_x - 240, H)],
            fill=(248, 229, 185, 14),
        )

        for k in range(24):
            px = int((k * 67 + i * 5) % (W - 70) + 35)
            py = int(((k * 53) - i * 14) % (H - 70) + 35)
            rr = 2 if k % 3 == 0 else 1
            draw.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(248, 225, 175, 155))

        frame = Image.alpha_composite(base, overlay)
        frame.paste(brand_dp, (DP_CX - DP_SIZE // 2, DP_CY - DP_SIZE // 2), brand_dp)

        top = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        td = ImageDraw.Draw(top)
        bezel_r = DP_SIZE // 2 + 2
        td.ellipse((DP_CX - bezel_r, DP_CY - bezel_r, DP_CX + bezel_r, DP_CY + bezel_r), outline=gold_light, width=3)

        for txt, font, y, color in (
            ("WITH GRATITUDE", kicker_font, 214, gold),
            (line1, main_font, 274, gold_light),
            (line2, brand_font, 338, gold),
            (sig, sig_font, 452, (235, 226, 206, 220)),
        ):
            bb = td.textbbox((0, 0), txt, font=font)
            tw = bb[2] - bb[0]
            td.text(((W - tw) / 2, y), txt, font=font, fill=color)

        frame = Image.alpha_composite(frame, top)
        frames.append(frame.convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=85,
        loop=0,
        optimize=True,
    )
    return buf.getvalue()


def build_watchlist_gif(
    full_name: str,
    user_id: int,
    dp_bytes: bytes | None = None,
    username: str | None = None,
    movies: list[dict] | None = None,
) -> bytes:
    """Ultra-luxury HD 960x540 animated /watchlist GIF with rotating user DP, movie count & official Versora Identity DP."""
    W, H = 960, 540
    DP_SIZE = 228
    DP_CX, DP_CY = 228, 266
    FRAMES = 28

    if dp_bytes:
        try:
            raw_img = Image.open(io.BytesIO(dp_bytes))
            base_dp = _circle_crop(raw_img, DP_SIZE)
        except Exception:
            base_dp = _make_monogram_avatar(full_name, DP_SIZE)
    else:
        base_dp = _make_monogram_avatar(full_name, DP_SIZE)

    brand_badge = _load_brand_dp(36)
    items = list(movies or [])
    count = len(items)
    avg_stars = round(sum(int(m.get("stars") or 0) for m in items) / count, 1) if count else 0.0

    clean_name = (full_name.strip() or "Cinephile")[:20]
    name_size = 44 if len(clean_name) <= 13 else 36
    kicker_font = _load_font(18, bold=True)
    name_font = _load_font(name_size, bold=True)
    stat_num_font = _load_font(30, bold=True)
    stat_lbl_font = _load_font(15, bold=True)
    list_font = _load_font(18, bold=True)
    star_font = _load_font(18, bold=False)
    badge_font = _load_font(15, bold=True)
    handle_font = _load_font(17, bold=False)

    gold = (212, 175, 110, 255)
    gold_light = (248, 229, 185, 255)
    gold_dim = (212, 175, 110, 108)
    ivory = (250, 246, 238, 255)
    muted = (205, 198, 186, 225)

    backdrop_rgb = _make_radial_backdrop(W, H, DP_CX, DP_CY)
    aura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura)
    halo_r = DP_SIZE // 2 + 48
    ad.ellipse((DP_CX - halo_r, DP_CY - halo_r, DP_CX + halo_r, DP_CY + halo_r), fill=(212, 175, 110, 68))
    aura = aura.filter(ImageFilter.GaussianBlur(28))

    handle_text = f"@{username.lstrip('@')}" if username else f"ID {user_id}"
    frames: list[Image.Image] = []

    for i in range(FRAMES):
        t = i / FRAMES
        angle = 360.0 * t
        rad = math.radians(angle)

        base = backdrop_rgb.convert("RGBA")
        base = Image.alpha_composite(base, aura)

        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        _draw_lux_frame(draw, W, H)

        # Diagonal soft light sweep
        sweep_x = int(-260 + (W + 520) * ((t * 1.1) % 1.0))
        draw.polygon(
            [(sweep_x, 0), (sweep_x + 125, 0), (sweep_x - 140, H), (sweep_x - 265, H)],
            fill=(248, 229, 185, 15),
        )

        # Drifting champagne gold bokeh sparkles
        for k in range(24):
            px = int((k * 71 + i * 5) % (W - 70) + 35)
            py = int(((k * 43) - i * 11) % (H - 70) + 35)
            rr = 2 if k % 3 == 0 else 1
            alpha = int(75 + 140 * abs(math.sin(rad + k * 0.85)))
            draw.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(248, 225, 175, alpha))

        # Orbiting metallic rings around user DP
        outer_r = DP_SIZE // 2 + 34
        draw.ellipse((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), outline=(212, 175, 110, 56), width=2)
        draw.arc((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), start=angle, end=angle + 118, fill=gold_light, width=6)
        draw.arc((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), start=angle + 180, end=angle + 298, fill=gold, width=6)

        mid_r = DP_SIZE // 2 + 19
        draw.arc((DP_CX - mid_r, DP_CY - mid_r, DP_CX + mid_r, DP_CY + mid_r), start=-angle * 2, end=-angle * 2 + 215, fill=gold_dim, width=3)

        for offset in (0.0, math.pi):
            ox = DP_CX + math.cos(rad + offset) * outer_r
            oy = DP_CY + math.sin(rad + offset) * outer_r
            draw.ellipse((ox - 9, oy - 9, ox + 9, oy + 9), fill=(248, 229, 185, 76))
            draw.ellipse((ox - 5, oy - 5, ox + 5, oy + 5), fill=gold_light)

        disc_r = DP_SIZE // 2 + 6
        draw.ellipse((DP_CX - disc_r, DP_CY - disc_r, DP_CX + disc_r, DP_CY + disc_r), fill=(15, 16, 22, 255), outline=gold, width=5)

        frame = Image.alpha_composite(base, overlay)

        # Smoothly rotate circular user DP (zero green square!)
        dp_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        rotated_dp = base_dp.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False)
        dp_layer.paste(rotated_dp, (DP_CX - DP_SIZE // 2, DP_CY - DP_SIZE // 2))
        frame = Image.alpha_composite(frame, dp_layer)

        top = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        td = ImageDraw.Draw(top)
        bezel_r = DP_SIZE // 2 + 2
        td.ellipse((DP_CX - bezel_r, DP_CY - bezel_r, DP_CX + bezel_r, DP_CY + bezel_r), outline=gold_light, width=3)

        # Vertical divider
        td.line((396, 84, 396, H - 96), fill=(212, 175, 110, 86), width=2)

        rx = 428
        td.text((rx, 66), f"{BRAND_NAME.upper()}  ·  CINEMA WATCHLIST", font=kicker_font, fill=gold)
        td.line((rx, 98, W - 52, 98), fill=gold_dim, width=2)

        td.text((rx, 114), clean_name, font=name_font, fill=ivory)
        td.text((rx, 168), handle_text, font=handle_font, fill=muted)

        # Stats pills: Total Films Rated + Avg / 4
        py = 206
        ph = 70
        p1_w = 230
        p2_w = 220
        td.rounded_rectangle((rx, py, rx + p1_w, py + ph), radius=12, fill=(20, 22, 30, 238), outline=(212, 175, 110, 170), width=2)
        td.text((rx + 18, py + 11), str(count), font=stat_num_font, fill=gold_light)
        td.text((rx + 18, py + 45), "FILMS RATED", font=stat_lbl_font, fill=gold)

        p2_x = rx + p1_w + 16
        td.rounded_rectangle((p2_x, py, p2_x + p2_w, py + ph), radius=12, fill=(20, 22, 30, 238), outline=(212, 175, 110, 125), width=2)
        td.text((p2_x + 18, py + 11), f"{avg_stars} / 4", font=stat_num_font, fill=ivory)
        td.text((p2_x + 18, py + 45), "AVERAGE STARS", font=stat_lbl_font, fill=gold)

        # Top 4 recent starred movies rendered directly on the card
        list_y = 298
        td.text((rx, list_y), "RECENT WATCHED", font=stat_lbl_font, fill=gold)
        list_y += 28
        if not items:
            td.text((rx, list_y + 8), "Rate any film with /letterboxd", font=list_font, fill=muted)
        else:
            for m in items[:4]:
                st = max(1, min(4, int(m.get("stars") or 1)))
                mtitle = str(m.get("title") or "Movie")[:24]
                yr = str(m.get("year") or "")
                label = f"{mtitle} ({yr})" if yr and yr != "N/A" else mtitle
                star_str = "★" * st + "☆" * (4 - st)
                td.text((rx, list_y), star_str, font=star_font, fill=gold_light)
                td.text((rx + 96, list_y), label, font=list_font, fill=ivory)
                list_y += 30

        frame = Image.alpha_composite(frame, top)
        frame = _draw_identity_watermark(frame, brand_badge, W - 52, H - 56, badge_font)
        frames.append(frame.convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=75,
        loop=0,
        optimize=True,
    )
    return buf.getvalue()


def build_welcome_gif() -> bytes:
    """Ultra-luxury HD 960x540 animated Welcome/Broadcast banner with Versora's official Identity DP (cached)."""
    global _WELCOME_GIF_CACHE
    if _WELCOME_GIF_CACHE is not None:
        return _WELCOME_GIF_CACHE

    W, H = 960, 540
    FRAMES = 28
    DP_SIZE = 116
    DP_CX, DP_CY = W // 2, 132

    brand_dp = _load_brand_dp(DP_SIZE)
    kicker_font = _load_font(17, bold=True)
    title_text = (BRAND_NAME.strip() or "VERSORA").upper()
    title_size = 76 if len(title_text) <= 8 else (64 if len(title_text) <= 11 else 52)
    title_font = _load_font(title_size, bold=True)
    sub_font = _load_font(20, bold=False)
    sig_font = _load_font(15, bold=True)

    gold = (212, 175, 110, 255)
    gold_light = (248, 229, 185, 255)
    ivory = (246, 240, 228, 232)

    backdrop_rgb = _make_radial_backdrop(W, H, DP_CX, DP_CY + 60)
    aura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura)
    ad.ellipse((DP_CX - 110, DP_CY - 110, DP_CX + 110, DP_CY + 110), fill=(212, 175, 110, 78))
    aura = aura.filter(ImageFilter.GaussianBlur(28))

    sub_text = (BRAND_SUBTITLE.strip() or "All-in-One Group Management Suite")[:56]
    sig = f"OFFICIAL  ·  @{(BOT_USERNAME or 'multivoxbot').lstrip('@')}   |   MOVIES  ·  LETTERBOXD  ·  WATCHLIST"
    frames: list[Image.Image] = []

    for i in range(FRAMES):
        t = i / FRAMES
        angle = 360.0 * t
        rad = math.radians(angle)

        base = backdrop_rgb.convert("RGBA")
        base = Image.alpha_composite(base, aura)
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        _draw_lux_frame(draw, W, H)

        # Diagonal soft champagne light sweep
        sweep_x = int(-260 + (W + 520) * ((t * 1.1) % 1.0))
        draw.polygon(
            [(sweep_x, 0), (sweep_x + 125, 0), (sweep_x - 140, H), (sweep_x - 265, H)],
            fill=(248, 229, 185, 15),
        )

        # Orbiting metallic rings around Versora Identity DP
        orbit_r = DP_SIZE // 2 + 16
        draw.ellipse((DP_CX - orbit_r, DP_CY - orbit_r, DP_CX + orbit_r, DP_CY + orbit_r), outline=(212, 175, 110, 62), width=2)
        draw.arc((DP_CX - orbit_r, DP_CY - orbit_r, DP_CX + orbit_r, DP_CY + orbit_r), start=angle, end=angle + 118, fill=gold_light, width=5)
        draw.arc((DP_CX - orbit_r, DP_CY - orbit_r, DP_CX + orbit_r, DP_CY + orbit_r), start=angle + 180, end=angle + 298, fill=gold, width=5)
        for offset in (0.0, math.pi):
            ox = DP_CX + math.cos(rad + offset) * orbit_r
            oy = DP_CY + math.sin(rad + offset) * orbit_r
            draw.ellipse((ox - 5, oy - 5, ox + 5, oy + 5), fill=gold_light)

        half_w = int(260 + 34 * math.sin(rad))
        draw.line((W // 2 - half_w, 260, W // 2 + half_w, 260), fill=gold, width=2)
        draw.line((W // 2 - half_w, 392, W // 2 + half_w, 392), fill=gold, width=2)

        for k in range(26):
            px = int((k * 67 + i * 5) % (W - 70) + 35)
            py = int(((k * 53) - i * 12) % (H - 70) + 35)
            rr = 2 if k % 3 == 0 else 1
            draw.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(248, 225, 175, 155))

        frame = Image.alpha_composite(base, overlay)
        frame.paste(brand_dp, (DP_CX - DP_SIZE // 2, DP_CY - DP_SIZE // 2), brand_dp)

        top = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        td = ImageDraw.Draw(top)
        bezel_r = DP_SIZE // 2 + 2
        td.ellipse((DP_CX - bezel_r, DP_CY - bezel_r, DP_CX + bezel_r, DP_CY + bezel_r), outline=gold_light, width=3)

        for txt, font, y, color in (
            ("PRIVATE CINEMA & MANAGEMENT", kicker_font, 222, gold),
            (title_text, title_font, 276, gold_light),
            (sub_text, sub_font, 408, ivory),
            (sig, sig_font, 462, (218, 208, 190, 210)),
        ):
            bb = td.textbbox((0, 0), txt, font=font)
            tw = bb[2] - bb[0]
            td.text(((W - tw) / 2, y), txt, font=font, fill=color)

        frame = Image.alpha_composite(frame, top)
        frames.append(frame.convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=80,
        loop=0,
        optimize=True,
    )
    _WELCOME_GIF_CACHE = buf.getvalue()
    return _WELCOME_GIF_CACHE


def build_nextwatch_gif(
    full_name: str,
    user_id: int,
    dp_bytes: bytes | None = None,
    username: str | None = None,
    movies: list[dict] | None = None,
) -> bytes:
    """Ultra-luxury HD 960x540 animated /nextwatch GIF with rotating user DP, queued count & Versora Identity DP + Name."""
    W, H = 960, 540
    DP_SIZE = 232
    DP_CX, DP_CY = 228, 266
    FRAMES = 28

    if dp_bytes:
        try:
            raw_img = Image.open(io.BytesIO(dp_bytes))
            base_dp = _circle_crop(raw_img, DP_SIZE)
        except Exception:
            base_dp = _make_monogram_avatar(full_name, DP_SIZE)
    else:
        base_dp = _make_monogram_avatar(full_name, DP_SIZE)

    brand_badge = _load_brand_dp(38)
    items = list(movies or [])
    count = len(items)

    clean_name = (full_name.strip() or "Cinephile")[:20]
    name_size = 46 if len(clean_name) <= 13 else 36
    kicker_font = _load_font(18, bold=True)
    name_font = _load_font(name_size, bold=True)
    stat_num_font = _load_font(32, bold=True)
    stat_lbl_font = _load_font(14, bold=True)
    list_font = _load_font(18, bold=True)
    idx_font = _load_font(17, bold=True)
    badge_font = _load_font(15, bold=True)
    handle_font = _load_font(17, bold=False)

    gold = (212, 175, 110, 255)
    gold_light = (248, 229, 185, 255)
    gold_dim = (212, 175, 110, 108)
    ivory = (250, 246, 238, 255)
    muted = (205, 198, 186, 225)

    backdrop_rgb = _make_radial_backdrop(W, H, DP_CX, DP_CY)
    aura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura)
    halo_r = DP_SIZE // 2 + 52
    ad.ellipse((DP_CX - halo_r, DP_CY - halo_r, DP_CX + halo_r, DP_CY + halo_r), fill=(212, 175, 110, 74))
    aura = aura.filter(ImageFilter.GaussianBlur(30))

    handle_text = f"@{username.lstrip('@')}" if username else f"ID {user_id}"
    frames: list[Image.Image] = []

    for i in range(FRAMES):
        t = i / FRAMES
        angle = 360.0 * t
        rad = math.radians(angle)

        base = backdrop_rgb.convert("RGBA")
        base = Image.alpha_composite(base, aura)

        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        _draw_lux_frame(draw, W, H)

        # Diagonal soft light sweep across the card
        sweep_x = int(-260 + (W + 520) * ((t * 1.1) % 1.0))
        draw.polygon(
            [(sweep_x, 0), (sweep_x + 130, 0), (sweep_x - 140, H), (sweep_x - 270, H)],
            fill=(248, 229, 185, 16),
        )

        # Champagne gold bokeh sparkles
        for k in range(26):
            px = int((k * 71 + i * 5) % (W - 70) + 35)
            py = int(((k * 43) - i * 11) % (H - 70) + 35)
            rr = 2 if k % 3 == 0 else 1
            alpha = int(78 + 145 * abs(math.sin(rad + k * 0.85)))
            draw.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(248, 225, 175, alpha))

        # Orbiting metallic gold arcs around rotating user DP
        outer_r = DP_SIZE // 2 + 34
        draw.ellipse((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), outline=(212, 175, 110, 60), width=2)
        draw.arc((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), start=angle, end=angle + 118, fill=gold_light, width=6)
        draw.arc((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), start=angle + 180, end=angle + 298, fill=gold, width=6)

        mid_r = DP_SIZE // 2 + 19
        draw.arc((DP_CX - mid_r, DP_CY - mid_r, DP_CX + mid_r, DP_CY + mid_r), start=-angle * 2, end=-angle * 2 + 215, fill=gold_dim, width=3)

        for offset in (0.0, math.pi):
            ox = DP_CX + math.cos(rad + offset) * outer_r
            oy = DP_CY + math.sin(rad + offset) * outer_r
            draw.ellipse((ox - 10, oy - 10, ox + 10, oy + 10), fill=(248, 229, 185, 82))
            draw.ellipse((ox - 5, oy - 5, ox + 5, oy + 5), fill=gold_light)

        disc_r = DP_SIZE // 2 + 6
        draw.ellipse((DP_CX - disc_r, DP_CY - disc_r, DP_CX + disc_r, DP_CY + disc_r), fill=(15, 16, 22, 255), outline=gold, width=5)

        frame = Image.alpha_composite(base, overlay)

        # Smoothly rotate circular user DP (zero green square!)
        dp_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        rotated_dp = base_dp.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False)
        dp_layer.paste(rotated_dp, (DP_CX - DP_SIZE // 2, DP_CY - DP_SIZE // 2))
        frame = Image.alpha_composite(frame, dp_layer)

        top = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        td = ImageDraw.Draw(top)
        bezel_r = DP_SIZE // 2 + 2
        td.ellipse((DP_CX - bezel_r, DP_CY - bezel_r, DP_CX + bezel_r, DP_CY + bezel_r), outline=gold_light, width=3)

        # Vertical luxury divider
        td.line((396, 82, 396, H - 96), fill=(212, 175, 110, 88), width=2)

        rx = 428
        td.text((rx, 64), f"{BRAND_NAME.upper()}  ·  NEXT WATCH QUEUE", font=kicker_font, fill=gold)
        td.line((rx, 96, W - 52, 96), fill=gold_dim, width=2)

        td.text((rx, 112), clean_name, font=name_font, fill=ivory)
        td.text((rx, 168), handle_text, font=handle_font, fill=muted)

        # Prominent stat pill: Films To Watch count
        py = 204
        ph = 72
        p1_w = 248
        p2_w = 202
        td.rounded_rectangle((rx, py, rx + p1_w, py + ph), radius=12, fill=(20, 22, 30, 240), outline=(212, 175, 110, 175), width=2)
        td.text((rx + 18, py + 9), str(count), font=stat_num_font, fill=gold_light)
        td.text((rx + 18, py + 47), "TO WATCH NEXT", font=stat_lbl_font, fill=gold)

        p2_x = rx + p1_w + 16
        td.rounded_rectangle((p2_x, py, p2_x + p2_w, py + ph), radius=12, fill=(20, 22, 30, 240), outline=(212, 175, 110, 125), width=2)
        td.text((p2_x + 18, py + 15), "QUEUED", font=_load_font(22, bold=True), fill=ivory)
        td.text((p2_x + 18, py + 47), "WATCH LATER LIST", font=stat_lbl_font, fill=gold)

        # Up to 4 latest queued films rendered cleanly right on the card
        list_y = 298
        td.text((rx, list_y), "UP NEXT ON YOUR LIST", font=stat_lbl_font, fill=gold)
        list_y += 28
        if not items:
            td.text((rx, list_y + 8), "Tap Watch Later on any movie", font=list_font, fill=muted)
        else:
            for idx_n, m in enumerate(items[:4], start=1):
                mtitle = str(m.get("title") or "Movie")[:27]
                yr = str(m.get("year") or "")
                label = f"{mtitle} ({yr})" if yr and yr != "N/A" else mtitle
                td.text((rx, list_y), f"0{idx_n}", font=idx_font, fill=gold_light)
                td.text((rx + 36, list_y), label, font=list_font, fill=ivory)
                list_y += 30

        frame = Image.alpha_composite(frame, top)
        # Official Versora Identity DP + Bot Name + @multivoxbot pill
        frame = _draw_identity_watermark(frame, brand_badge, W - 52, H - 56, badge_font)
        frames.append(frame.convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=75,
        loop=0,
        optimize=True,
    )
    return buf.getvalue()


def build_profile_card_gif(
    full_name: str,
    user_id: int,
    dp_bytes: bytes | None = None,
    username: str | None = None,
    stats: dict | None = None,
) -> bytes:
    """Ultra-luxury HD 960x540 animated Cinema Passport card with rotating user DP, rank & Versora Identity DP."""
    W, H = 960, 540
    DP_SIZE = 228
    DP_CX, DP_CY = 226, 266
    FRAMES = 28

    if dp_bytes:
        try:
            raw_img = Image.open(io.BytesIO(dp_bytes))
            base_dp = _circle_crop(raw_img, DP_SIZE)
        except Exception:
            base_dp = _make_monogram_avatar(full_name, DP_SIZE)
    else:
        base_dp = _make_monogram_avatar(full_name, DP_SIZE)

    brand_badge = _load_brand_dp(38)
    st = stats or {}
    watched = int(st.get("watched") or 0)
    queued = int(st.get("queued") or 0)
    avg_stars = float(st.get("avg_stars") or 0.0)
    rank_label = str(st.get("rank") or "New Member").upper()
    fav_title = str(st.get("fav_title") or "").strip()
    fav_year = str(st.get("fav_year") or "").strip()
    fav_stars = int(st.get("fav_stars") or 0)

    clean_name = (full_name.strip() or "Cinephile")[:20]
    name_size = 46 if len(clean_name) <= 13 else 36
    kicker_font = _load_font(17, bold=True)
    name_font = _load_font(name_size, bold=True)
    rank_font = _load_font(16, bold=True)
    stat_num_font = _load_font(30, bold=True)
    stat_lbl_font = _load_font(13, bold=True)
    fav_font = _load_font(19, bold=True)
    handle_font = _load_font(16, bold=False)
    badge_font = _load_font(15, bold=True)

    gold = (212, 175, 110, 255)
    gold_light = (248, 229, 185, 255)
    gold_dim = (212, 175, 110, 110)
    ivory = (250, 246, 238, 255)
    muted = (205, 198, 186, 225)

    backdrop_rgb = _make_radial_backdrop(W, H, DP_CX, DP_CY)
    aura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura)
    halo_r = DP_SIZE // 2 + 54
    ad.ellipse((DP_CX - halo_r, DP_CY - halo_r, DP_CX + halo_r, DP_CY + halo_r), fill=(212, 175, 110, 78))
    aura = aura.filter(ImageFilter.GaussianBlur(30))

    handle_text = f"@{username.lstrip('@')}  ·  ID {user_id}" if username else f"ID {user_id}"
    frames: list[Image.Image] = []

    for i in range(FRAMES):
        t = i / FRAMES
        angle = 360.0 * t
        rad = math.radians(angle)

        base = backdrop_rgb.convert("RGBA")
        base = Image.alpha_composite(base, aura)

        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        _draw_lux_frame(draw, W, H)

        sweep_x = int(-260 + (W + 520) * ((t * 1.1) % 1.0))
        draw.polygon(
            [(sweep_x, 0), (sweep_x + 130, 0), (sweep_x - 140, H), (sweep_x - 270, H)],
            fill=(248, 229, 185, 16),
        )

        for k in range(28):
            px = int((k * 71 + i * 5) % (W - 70) + 35)
            py = int(((k * 43) - i * 11) % (H - 70) + 35)
            rr = 2 if k % 3 == 0 else 1
            alpha = int(78 + 145 * abs(math.sin(rad + k * 0.85)))
            draw.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(248, 225, 175, alpha))

        outer_r = DP_SIZE // 2 + 34
        draw.ellipse((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), outline=(212, 175, 110, 62), width=2)
        draw.arc((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), start=angle, end=angle + 120, fill=gold_light, width=6)
        draw.arc((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), start=angle + 180, end=angle + 300, fill=gold, width=6)

        mid_r = DP_SIZE // 2 + 19
        draw.arc((DP_CX - mid_r, DP_CY - mid_r, DP_CX + mid_r, DP_CY + mid_r), start=-angle * 2, end=-angle * 2 + 215, fill=gold_dim, width=3)

        for offset in (0.0, math.pi):
            ox = DP_CX + math.cos(rad + offset) * outer_r
            oy = DP_CY + math.sin(rad + offset) * outer_r
            draw.ellipse((ox - 10, oy - 10, ox + 10, oy + 10), fill=(248, 229, 185, 82))
            draw.ellipse((ox - 5, oy - 5, ox + 5, oy + 5), fill=gold_light)

        disc_r = DP_SIZE // 2 + 6
        draw.ellipse((DP_CX - disc_r, DP_CY - disc_r, DP_CX + disc_r, DP_CY + disc_r), fill=(15, 16, 22, 255), outline=gold, width=5)

        frame = Image.alpha_composite(base, overlay)

        dp_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        rotated_dp = base_dp.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False)
        dp_layer.paste(rotated_dp, (DP_CX - DP_SIZE // 2, DP_CY - DP_SIZE // 2))
        frame = Image.alpha_composite(frame, dp_layer)

        top = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        td = ImageDraw.Draw(top)
        bezel_r = DP_SIZE // 2 + 2
        td.ellipse((DP_CX - bezel_r, DP_CY - bezel_r, DP_CX + bezel_r, DP_CY + bezel_r), outline=gold_light, width=3)
        td.line((392, 78, 392, H - 96), fill=(212, 175, 110, 88), width=2)

        rx = 424
        td.text((rx, 62), f"{BRAND_NAME.upper()}  ·  CINEMA PASSPORT", font=kicker_font, fill=gold)
        td.line((rx, 92, W - 52, 92), fill=gold_dim, width=2)

        td.text((rx, 108), clean_name, font=name_font, fill=ivory)
        td.text((rx, 162), handle_text, font=handle_font, fill=muted)

        # Gold Rank badge pill
        rbb = td.textbbox((0, 0), rank_label, font=rank_font)
        rw_px = (rbb[2] - rbb[0]) + 34
        td.rounded_rectangle((rx, 194, rx + rw_px, 228), radius=17, fill=(212, 175, 110, 42), outline=gold_light, width=2)
        td.text((rx + 17, 201), rank_label, font=rank_font, fill=gold_light)

        # 3 live stat pills
        py = 248
        ph = 76
        gap = 12
        pw = 152
        for idx_p, (val, lbl) in enumerate((
            (str(watched), "WATCHED"),
            (str(queued), "NEXT WATCH"),
            (f"{avg_stars:.1f} / 4", "AVG RATING"),
        )):
            px1 = rx + idx_p * (pw + gap)
            td.rounded_rectangle((px1, py, px1 + pw, py + ph), radius=12, fill=(20, 22, 30, 240), outline=(212, 175, 110, 160), width=2)
            td.text((px1 + 16, py + 11), val, font=stat_num_font, fill=gold_light)
            td.text((px1 + 16, py + 50), lbl, font=stat_lbl_font, fill=gold)

        # Top Favorite Film strip
        td.rounded_rectangle((rx, 344, W - 52, 418), radius=12, fill=(18, 20, 28, 232), outline=(212, 175, 110, 110), width=2)
        td.text((rx + 18, 356), "TOP FAVORITE FILM", font=stat_lbl_font, fill=gold)
        if fav_title:
            yr_txt = f" ({fav_year})" if fav_year and fav_year != "N/A" else ""
            star_txt = "  " + ("★" * max(1, min(4, fav_stars))) if fav_stars else ""
            td.text((rx + 18, 380), f"{fav_title[:26]}{yr_txt}{star_txt}", font=fav_font, fill=ivory)
        else:
            td.text((rx + 18, 380), "Rate any film with /imdb or /letterboxd", font=_load_font(17, bold=False), fill=muted)

        frame = Image.alpha_composite(frame, top)
        frame = _draw_identity_watermark(frame, brand_badge, W - 52, H - 56, badge_font)
        frames.append(frame.convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=75,
        loop=0,
        optimize=True,
    )
    return buf.getvalue()
