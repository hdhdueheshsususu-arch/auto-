import io
import math
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from config import BRAND_NAME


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
    """Luxury gold-rimmed metallic monogram medallion when a user has no DP photo."""
    avatar = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(avatar)
    draw.ellipse((0, 0, size - 1, size - 1), fill=(26, 20, 14, 255))
    draw.ellipse((10, 10, size - 11, size - 11), outline=(212, 175, 110, 220), width=4)
    draw.ellipse((20, 20, size - 21, size - 21), outline=(245, 225, 178, 90), width=2)
    initial = (name.strip() or "V")[0].upper()
    font = _load_font(int(size * 0.46), bold=True)
    bbox = draw.textbbox((0, 0), initial, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(
        ((size - tw) / 2 - bbox[0], (size - th) / 2 - bbox[1]),
        initial,
        font=font,
        fill=(245, 225, 178, 255),
    )
    return avatar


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


def build_rotating_dp_gif(
    full_name: str,
    user_id: int,
    dp_bytes: bytes | None = None,
    username: str | None = None,
) -> bytes:
    """Create an ultra-luxury HD 960x540 looping GIF with the user's DP rotating smoothly (zero green-box bug)."""
    W, H = 960, 540
    DP_SIZE = 236
    DP_CX, DP_CY = 258, 270
    FRAMES = 28

    if dp_bytes:
        try:
            raw_img = Image.open(io.BytesIO(dp_bytes))
            base_dp = _circle_crop(raw_img, DP_SIZE)
        except Exception:
            base_dp = _make_monogram_avatar(full_name, DP_SIZE)
    else:
        base_dp = _make_monogram_avatar(full_name, DP_SIZE)

    clean_name = (full_name.strip() or "VIP Member")[:22]
    # Auto-size name cleanly so long names never overflow
    name_size = 50 if len(clean_name) <= 13 else (42 if len(clean_name) <= 17 else 35)
    kicker_font = _load_font(20, bold=True)
    name_font = _load_font(name_size, bold=True)
    id_label_font = _load_font(20, bold=True)
    id_font = _load_font(28, bold=True)
    handle_font = _load_font(21, bold=False)
    tag_font = _load_font(18, bold=False)

    backdrop_rgb = _make_radial_backdrop(W, H, DP_CX, DP_CY)
    # Soft persistent shadow & aura behind the DP
    aura = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ad = ImageDraw.Draw(aura)
    halo_r = DP_SIZE // 2 + 46
    ad.ellipse(
        (DP_CX - halo_r, DP_CY - halo_r, DP_CX + halo_r, DP_CY + halo_r),
        fill=(212, 175, 110, 58),
    )
    aura = aura.filter(ImageFilter.GaussianBlur(28))

    gold = (212, 175, 110, 255)
    gold_light = (248, 229, 185, 255)
    gold_dim = (212, 175, 110, 105)
    ivory = (250, 246, 238, 255)
    muted = (205, 198, 186, 230)

    # Pre-render crisp rotating DP background base (always solid dark behind circle before compositing)
    handle_text = f"@{username.lstrip('@')}" if username else "Verified Telegram Member"
    frames: list[Image.Image] = []

    for i in range(FRAMES):
        t = i / FRAMES
        angle = 360.0 * t
        rad = math.radians(angle)

        # Start from opaque RGB backdrop converted cleanly to RGBA
        base = backdrop_rgb.convert("RGBA")
        base = Image.alpha_composite(base, aura)

        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)

        # Luxury outer hairline frame + corner brackets
        _draw_lux_frame(draw, W, H)

        # Diagonal soft light sweep across the card
        sweep_x = int(-260 + (W + 520) * ((t * 1.1) % 1.0))
        sweep_poly = [
            (sweep_x, 0),
            (sweep_x + 120, 0),
            (sweep_x - 140, H),
            (sweep_x - 260, H),
        ]
        draw.polygon(sweep_poly, fill=(248, 229, 185, 14))

        # Drifting champagne gold bokeh sparkles
        for k in range(22):
            px = int((k * 71 + i * 5) % (W - 70) + 35)
            py = int(((k * 43) - i * 11) % (H - 70) + 35)
            rr = 2 if k % 3 == 0 else 1
            alpha = int(70 + 130 * abs(math.sin(rad + k * 0.9)))
            draw.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(248, 225, 175, alpha))

        # Outer & inner counter-rotating metallic orbital arcs
        outer_r = DP_SIZE // 2 + 34
        draw.ellipse((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), outline=(212, 175, 110, 48), width=2)
        draw.arc((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), start=angle, end=angle + 115, fill=gold_light, width=6)
        draw.arc((DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r), start=angle + 180, end=angle + 295, fill=gold, width=6)

        mid_r = DP_SIZE // 2 + 19
        draw.arc((DP_CX - mid_r, DP_CY - mid_r, DP_CX + mid_r, DP_CY + mid_r), start=-angle * 2, end=-angle * 2 + 210, fill=gold_dim, width=3)

        # Twin orbiting pearl diamonds
        for offset in (0.0, math.pi):
            ox = DP_CX + math.cos(rad + offset) * outer_r
            oy = DP_CY + math.sin(rad + offset) * outer_r
            draw.ellipse((ox - 9, oy - 9, ox + 9, oy + 9), fill=(248, 229, 185, 70))
            draw.ellipse((ox - 5, oy - 5, ox + 5, oy + 5), fill=gold_light)

        # Solid obsidian ring disc behind DP so rotation alpha NEVER shows garbage pixels
        disc_r = DP_SIZE // 2 + 6
        draw.ellipse((DP_CX - disc_r, DP_CY - disc_r, DP_CX + disc_r, DP_CY + disc_r), fill=(15, 16, 22, 255), outline=gold, width=5)

        # Composite overlay before placing rotated DP
        frame = Image.alpha_composite(base, overlay)

        # Smoothly rotate circular DP cleanly via alpha_composite (ZERO green square!)
        dp_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        rotated_dp = base_dp.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False)
        dp_layer.paste(rotated_dp, (DP_CX - DP_SIZE // 2, DP_CY - DP_SIZE // 2))
        frame = Image.alpha_composite(frame, dp_layer)

        # Crisp front bezel ring + right-side luxury editorial text
        top_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        td = ImageDraw.Draw(top_layer)
        bezel_r = DP_SIZE // 2 + 2
        td.ellipse((DP_CX - bezel_r, DP_CY - bezel_r, DP_CX + bezel_r, DP_CY + bezel_r), outline=gold_light, width=3)

        # Subtle vertical divider separating DP & Member details
        td.line((438, 118, 438, H - 118), fill=(212, 175, 110, 80), width=2)

        rx = 478
        td.text((rx, 116), f"{BRAND_NAME.upper()}  ·  VIP MEMBER CARD", font=kicker_font, fill=gold)
        td.line((rx, 152, W - 62, 152), fill=gold_dim, width=2)

        # Member Full Name (HUGE & crisp)
        td.text((rx, 176), clean_name, font=name_font, fill=ivory)

        # Username
        td.text((rx, 240), handle_text, font=handle_font, fill=muted)

        # Luxury dark pill displaying User ID prominently
        pill_y = 290
        pill_h = 62
        td.rounded_rectangle(
            (rx, pill_y, W - 62, pill_y + pill_h),
            radius=12,
            fill=(20, 22, 30, 235),
            outline=(212, 175, 110, 145),
            width=2,
        )
        td.text((rx + 20, pill_y + 18), "ID", font=id_label_font, fill=gold)
        td.line((rx + 56, pill_y + 14, rx + 56, pill_y + pill_h - 14), fill=gold_dim, width=2)
        td.text((rx + 74, pill_y + 14), str(user_id), font=id_font, fill=gold_light)

        # Bottom subtle brand promise
        td.text((rx, 382), "No Ads · Dedicated Updates Only", font=tag_font, fill=muted)

        frame = Image.alpha_composite(frame, top_layer)

        # CRITICAL: Always convert RGBA -> opaque RGB BEFORE GIF quantization (eliminates green/blue boxes!)
        rgb_frame = frame.convert("RGB")
        frames.append(rgb_frame.quantize(colors=256, method=Image.Quantize.MEDIANCUT))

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


def build_thanks_gif() -> bytes:
    """Ultra-luxury HD 960x540 animated GIF displaying THANKS FOR USING VERSORA BOT."""
    W, H = 960, 540
    FRAMES = 24
    kicker_font = _load_font(22, bold=True)
    main_font = _load_font(52, bold=True)
    brand_font = _load_font(60, bold=True)
    gold = (212, 175, 110, 255)
    gold_light = (248, 229, 185, 255)
    gold_dim = (212, 175, 110, 110)

    backdrop_rgb = _make_radial_backdrop(W, H, W // 2, H // 2)
    frames: list[Image.Image] = []

    line1 = "THANKS FOR USING"
    line2 = f"{BRAND_NAME.upper()} BOT"

    for i in range(FRAMES):
        t = i / FRAMES
        rad = t * math.tau
        base = backdrop_rgb.convert("RGBA")
        overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        draw = ImageDraw.Draw(overlay)
        _draw_lux_frame(draw, W, H)

        half_w = int(250 + 40 * math.sin(rad))
        draw.line((W // 2 - half_w, 198, W // 2 + half_w, 198), fill=gold, width=3)
        draw.line((W // 2 - half_w, 374, W // 2 + half_w, 374), fill=gold, width=3)

        for k in range(22):
            px = int((k * 67 + i * 5) % (W - 70) + 35)
            py = int(((k * 53) - i * 14) % (H - 70) + 35)
            rr = 2 if k % 3 == 0 else 1
            draw.ellipse((px - rr, py - rr, px + rr, py + rr), fill=(248, 225, 175, 150))

        for txt, font, y, color in (
            ("WITH GRATITUDE", kicker_font, 146, gold),
            (line1, main_font, 222, gold_light),
            (line2, brand_font, 290, gold),
        ):
            bb = draw.textbbox((0, 0), txt, font=font)
            tw = bb[2] - bb[0]
            draw.text(((W - tw) / 2, y), txt, font=font, fill=color)

        frame = Image.alpha_composite(base, overlay)
        frames.append(frame.convert("RGB").quantize(colors=256, method=Image.Quantize.MEDIANCUT))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=95,
        loop=0,
        optimize=True,
    )
    return buf.getvalue()
