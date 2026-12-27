import io
import math
from PIL import Image, ImageDraw, ImageFont

from config import BRAND_NAME


def _load_font(size: int, bold: bool = False):
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "arialbd.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "arial.ttf",
        ]
    )
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    return ImageFont.load_default()


def _make_monogram_avatar(name: str, size: int) -> Image.Image:
    avatar = Image.new("RGBA", (size, size), (24, 20, 14, 255))
    draw = ImageDraw.Draw(avatar)
    draw.ellipse((4, 4, size - 4, size - 4), fill=(36, 28, 17, 255), outline=(212, 175, 110, 255), width=4)
    initial = (name.strip() or "V")[0].upper()
    font = _load_font(int(size * 0.48), bold=True)
    bbox = draw.textbbox((0, 0), initial, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.text(((size - tw) / 2, (size - th) / 2 - 4), initial, font=font, fill=(245, 225, 178, 255))
    return avatar


def _circle_crop(img: Image.Image, size: int) -> Image.Image:
    cropped = img.convert("RGBA").resize((size, size), Image.Resampling.LANCZOS)
    mask = Image.new("L", (size, size), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.ellipse((0, 0, size, size), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(cropped, (0, 0), mask)
    return out


def build_rotating_dp_gif(full_name: str, user_id: int, dp_bytes: bytes | None = None) -> bytes:
    """Create a luxury looping GIF with the user's circular DP smoothly rotating."""
    W, H = 640, 360
    DP_SIZE = 152
    DP_CX, DP_CY = 185, 180
    FRAMES = 24

    if dp_bytes:
        try:
            raw_img = Image.open(io.BytesIO(dp_bytes))
            base_dp = _circle_crop(raw_img, DP_SIZE)
        except Exception:
            base_dp = _make_monogram_avatar(full_name, DP_SIZE)
    else:
        base_dp = _make_monogram_avatar(full_name, DP_SIZE)

    title_font = _load_font(30, bold=True)
    sub_font = _load_font(16, bold=True)
    id_font = _load_font(18, bold=False)
    tag_font = _load_font(13, bold=False)

    clean_name = (full_name.strip() or "Member")[:18]
    gold = (212, 175, 110, 255)
    gold_light = (245, 225, 178, 255)
    gold_dim = (212, 175, 110, 90)
    frames: list[Image.Image] = []

    for i in range(FRAMES):
        angle = (360.0 * i) / FRAMES
        rad = math.radians(angle)

        canvas = Image.new("RGBA", (W, H), (10, 11, 15, 255))
        draw = ImageDraw.Draw(canvas)

        # Luxury hairline frame + corner ticks
        draw.rectangle((18, 18, W - 18, H - 18), outline=gold_dim, width=1)
        tick = 14
        for cx, cy, sx, sy in ((18, 18, 1, 1), (W - 18, 18, -1, 1), (18, H - 18, 1, -1), (W - 18, H - 18, -1, -1)):
            draw.line((cx, cy, cx + sx * tick, cy), fill=gold, width=2)
            draw.line((cx, cy, cx, cy + sy * tick), fill=gold, width=2)

        # Subtle floating gold dust motes
        for k in range(14):
            px = int((k * 53 + i * 2) % (W - 40) + 20)
            py = int(((k * 37) - i * 15) % (H - 40) + 20)
            r = 1 if k % 2 == 0 else 2
            alpha = int(80 + 90 * abs(math.sin(rad + k)))
            draw.ellipse((px - r, py - r, px + r, py + r), fill=(240, 204, 132, alpha))

        # Rotating golden orbital arcs around the DP
        outer_r = DP_SIZE // 2 + 22
        bbox_outer = (DP_CX - outer_r, DP_CY - outer_r, DP_CX + outer_r, DP_CY + outer_r)
        draw.arc(bbox_outer, start=angle, end=angle + 125, fill=gold, width=4)
        draw.arc(bbox_outer, start=angle + 180, end=angle + 305, fill=gold, width=4)

        inner_r = DP_SIZE // 2 + 12
        bbox_inner = (DP_CX - inner_r, DP_CY - inner_r, DP_CX + inner_r, DP_CY + inner_r)
        draw.arc(bbox_inner, start=-angle * 2, end=-angle * 2 + 220, fill=gold_dim, width=2)

        # Orbiting pearl node
        ox = DP_CX + math.cos(rad) * outer_r
        oy = DP_CY + math.sin(rad) * outer_r
        draw.ellipse((ox - 4, oy - 4, ox + 4, oy + 4), fill=gold_light)

        # Smoothly rotating circular DP
        rotated_dp = base_dp.rotate(-angle, resample=Image.Resampling.BICUBIC, expand=False)
        canvas.paste(rotated_dp, (DP_CX - DP_SIZE // 2, DP_CY - DP_SIZE // 2), rotated_dp)

        ring_r = DP_SIZE // 2 + 2
        draw.ellipse((DP_CX - ring_r, DP_CY - ring_r, DP_CX + ring_r, DP_CY + ring_r), outline=gold, width=3)

        # Right-side luxury member details
        rx = 315
        draw.text((rx, 108), f"{BRAND_NAME.upper()}  ·  VIP CARD", font=sub_font, fill=gold)
        draw.line((rx, 136, W - 46, 136), fill=gold_dim, width=2)
        draw.text((rx, 152), clean_name, font=title_font, fill=(248, 244, 234, 255))
        draw.text((rx, 198), f"ID : {user_id}", font=id_font, fill=gold_light)
        draw.text((rx, 232), "No Ads · Urgent Updates Only", font=tag_font, fill=(205, 198, 186, 220))

        frames.append(canvas.convert("P", palette=Image.Palette.ADAPTIVE, colors=128))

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


def build_thanks_gif() -> bytes:
    """Fallback animated GIF displaying THANKS FOR USING VERSORA BOT."""
    W, H = 640, 360
    FRAMES = 20
    kicker_font = _load_font(15, bold=True)
    main_font = _load_font(34, bold=True)
    brand_font = _load_font(40, bold=True)
    gold = (212, 175, 110, 255)
    gold_light = (245, 225, 178, 255)
    gold_dim = (212, 175, 110, 90)
    frames: list[Image.Image] = []

    line1 = "THANKS FOR USING"
    line2 = f"{BRAND_NAME.upper()} BOT"

    for i in range(FRAMES):
        t = i / FRAMES
        rad = t * math.tau
        canvas = Image.new("RGBA", (W, H), (10, 11, 15, 255))
        draw = ImageDraw.Draw(canvas)
        draw.rectangle((18, 18, W - 18, H - 18), outline=gold_dim, width=1)

        half_w = int(160 + 28 * math.sin(rad))
        draw.line((W // 2 - half_w, 128, W // 2 + half_w, 128), fill=gold, width=2)
        draw.line((W // 2 - half_w, 246, W // 2 + half_w, 246), fill=gold, width=2)

        for k in range(16):
            px = int((k * 47 + i * 3) % (W - 40) + 20)
            py = int(((k * 59) - i * 16) % (H - 40) + 20)
            draw.ellipse((px - 1, py - 1, px + 1, py + 1), fill=(240, 204, 132, 140))

        for txt, font, y, color in (
            ("WITH GRATITUDE", kicker_font, 94, gold),
            (line1, main_font, 148, gold_light),
            (line2, brand_font, 192, gold),
        ):
            bb = draw.textbbox((0, 0), txt, font=font)
            tw = bb[2] - bb[0]
            draw.text(((W - tw) / 2, y), txt, font=font, fill=color)

        frames.append(canvas.convert("P", palette=Image.Palette.ADAPTIVE, colors=128))

    buf = io.BytesIO()
    frames[0].save(
        buf,
        format="GIF",
        save_all=True,
        append_images=frames[1:],
        duration=110,
        loop=0,
        optimize=True,
    )
    return buf.getvalue()
