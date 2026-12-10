"""wishlist_pdf.py — liste de souhaits en PDF (A4), dessinée avec Cairo.

Même principe que la rétrospective (`export_draw`) : une pile de blocs insécables (en-tête, une carte
par jeu, pied de page) répartis sur des pages A4. Chaque magasin est une étiquette cliquable qui
mène à sa fiche, et le meilleur prix est mis en avant comme dans l'application.
"""
import time

import cairo

from i18n import get_lang, tr
from . import export_draw as X
from .wishlist import STORE_LABEL, group_demo, group_image, price_label, strictly_best, wishlist_cover_file

COVER = (34, 48)
CARD_PAD = 7
CHIP_H = 20
CHIP_GAP = 5
CHIP_SIZE = 11
NAME_MIN = 260                 # largeur gardée au nom quand les étiquettes tiennent sur sa ligne


def text_width(cr, s, size, bold=False):
    """Largeur d'une ligne de texte, mesurée comme `export_draw.text` la dessinerait."""
    if X.HAVE_PANGO:
        layout = X.PangoCairo.create_layout(cr)
        fd = X.Pango.FontDescription()
        fd.set_family(X.FONT)
        fd.set_weight(X.Pango.Weight.BOLD if bold else X.Pango.Weight.NORMAL)
        fd.set_absolute_size(size * X.Pango.SCALE)
        layout.set_font_description(fd)
        layout.set_text(s, -1)
        return layout.get_pixel_size()[0]
    cr.select_font_face(X.FONT, cairo.FONT_SLANT_NORMAL,
                        cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    cr.set_font_size(size)
    return cr.text_extents(s).x_advance


def _link_attr(url):
    """Attribut de lien PDF : l'adresse entre apostrophes, les siennes encodées."""
    return "uri='" + url.replace("'", "%27").replace("\\", "%5C") + "'"


def _chips(g):
    """Étiquettes d'un jeu : (texte, adresse, style) — style best | unlisted | demo | ''."""
    win = strictly_best(g)
    out = []
    for e in g["entries"]:
        price = price_label(e)
        if e["discount"] > 0 and e["price"] > 0:
            price += f"  −{e['discount']} %"
        label = STORE_LABEL.get(e["source"], e["source"]) + (f" · {price}" if price else "")
        style = "best" if win is not None and e["id"] == win["id"] else ("" if e["listed"] else "unlisted")
        out.append((label, e["url"], style))
    demo = group_demo(g)
    if demo:
        out.append((tr("Demo"), demo, "demo"))
    return out


def _cover(g):
    image = group_image(g)
    f = wishlist_cover_file(image) if image else None
    return X.cover_surface(f, *COVER) if f is not None and f.exists() else None


def b_game(g, covers):
    """Bloc d'un jeu : jaquette, nom, mentions « accès anticipé » et « dans la bibliothèque », étiquettes des magasins."""
    def draw(cr, th, _d, y):
        left = CARD_PAD + COVER[0] + 12
        inner = X.CW - left - CARD_PAD
        chips = _chips(g)
        sub = " · ".join(([tr("Early Access")] if g["early_access"] else [])
                         + ([tr("In the library")] if g["owned"] else []))
        widths = [text_width(cr, label, CHIP_SIZE, bold=st == "best") + 14 for label, _u, st in chips]
        row_w = sum(widths) + CHIP_GAP * max(0, len(widths) - 1)
        base = COVER[1] + 2 * CARD_PAD
        if row_w <= inner - NAME_MIN:
            # une seule ligne : le nom à gauche, les étiquettes alignées à droite, centrées verticalement
            name_w = inner - row_w - 16
            x0 = left + inner - row_w
            cy = y + (base - CHIP_H) / 2
            pos = []
            for w in widths:
                pos.append((x0, cy, w))
                x0 += w + CHIP_GAP
            h = base
            name_y = y + (base - (34 if sub else 18)) / 2
        else:
            # trop d'étiquettes : elles passent sous le nom, renvoyées à la ligne
            name_w = inner
            top = CARD_PAD + 20 + (15 if sub else 0) + 4
            pos, x, line = [], 0.0, 0
            for w in widths:
                if x and x + w > inner:
                    x, line = 0.0, line + 1
                pos.append((left + x, y + top + line * (CHIP_H + CHIP_GAP), w))
                x += w + CHIP_GAP
            h = max(base, top + (line + 1) * (CHIP_H + CHIP_GAP) - CHIP_GAP + CARD_PAD)
            name_y = y + CARD_PAD
        X.rrect(cr, 0, y, X.CW, h, 10, th["card"])
        surf = covers.get(id(g))
        if surf is not None:
            cr.save()
            cr.rectangle(CARD_PAD, y + CARD_PAD, *COVER)
            cr.clip()
            cr.set_source_surface(surf, CARD_PAD, y + CARD_PAD)
            cr.paint_with_alpha(0.55 if g["owned"] else 1.0)
            cr.restore()
        else:
            X.rrect(cr, CARD_PAD, y + CARD_PAD, COVER[0], COVER[1], 6, th["line"])
        X.text(cr, g["name"], left, name_y, 14, th["dim"] if g["owned"] else th["text"],
               bold=True, width=name_w)
        if sub:
            X.text(cr, sub, left, name_y + 18, 11, th["dim"], width=name_w)
        for (label, url, style), (x, cy, w) in zip(chips, pos):
            color = {"best": th["up"], "demo": th["accent"], "unlisted": th["dim"]}.get(style, th["text"])
            X.rrect(cr, x, cy, w, CHIP_H, 6, color)
            X.rrect(cr, x + 1, cy + 1, w - 2, CHIP_H - 2, 5, th["card"])
            if url:
                cr.tag_begin(cairo.TAG_LINK, _link_attr(url))
            X.text(cr, label, x + 7, cy + 4, CHIP_SIZE, color, bold=style == "best")
            if url:
                cr.tag_end(cairo.TAG_LINK)
        return h + 6
    return draw


def b_header(title, sub):
    def draw(cr, th, _d, y):
        h = X.text(cr, "LUDODEX · " + tr("Wishlist").upper(), 0, y, 13, th["dim"])
        h += X.text(cr, title, 0, y + h + 2, 34, th["text"], bold=True)
        h += X.text(cr, sub, 0, y + h + 4, 15, th["dim"], width=X.CW)
        return h + 18
    return draw


def b_footer(date):
    def draw(cr, th, _d, y):
        return X.text(cr, tr("Generated by Ludodex on {date}", date=date), 0, y + 8, 11, th["dim"],
                      width=X.CW, align="center") + 8
    return draw


def write_pdf(groups, path, now=None, theme="light"):
    """PDF A4 des jeux `groups` (dans cet ordre) ; renvoie le nombre de pages."""
    th = X.THEMES[theme]
    t = time.localtime(now or time.time())
    date = time.strftime("%d/%m/%Y" if get_lang() == "fr" else "%Y-%m-%d", t)
    covers = {id(g): s for g in groups if (s := _cover(g)) is not None}
    blocks = [b_header(tr("Wishlist"), tr("{n} game(s)", n=len(groups)) + f" — {date}")]
    blocks += [b_game(g, covers) for g in groups]
    blocks.append(b_footer(time.strftime("%d/%m/%Y %H:%M", t)))
    heights = X._measure(blocks, th, None)
    pw, ph = X.A4
    s = (pw - 2 * X.A4_MARGIN) / X.CW
    page_h = (ph - 2 * X.A4_MARGIN) / s
    surf = cairo.PDFSurface(str(path), pw, ph)
    surf.set_metadata(cairo.PDF_METADATA_TITLE, f"Ludodex — {tr('Wishlist')}")
    surf.set_metadata(cairo.PDF_METADATA_CREATOR, "Ludodex")
    cr = cairo.Context(surf)
    pages = X.paginate(heights, page_h)
    for n, idx in enumerate(pages):
        if n:
            cr.show_page()
        cr.set_source_rgb(*X.rgb(th["bg"]))
        cr.paint()
        cr.save()
        cr.translate(X.A4_MARGIN, X.A4_MARGIN)
        cr.scale(s, s)
        y = 0.0
        for i in idx:
            blocks[i](cr, th, None, y)
            y += heights[i]
        cr.restore()
    surf.finish()
    return len(pages)
