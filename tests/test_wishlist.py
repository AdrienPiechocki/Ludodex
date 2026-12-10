"""Listes de souhaits : Steam et GOG synchronisés (réseau simulé), saisies manuelles, regroupement."""
import json
import sqlite3

import pytest

from core import wishlist as W
from core.migrations import migrate


@pytest.fixture
def con(monkeypatch):
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    migrate(c)
    monkeypatch.setattr(W, "country", lambda _c: "FR")
    monkeypatch.setattr(W, "steam_id64", lambda _c: "7656")
    monkeypatch.setattr(W, "gog_logged_in", lambda _c: True)
    monkeypatch.setattr(W, "gog_access_token", lambda _c, fetch=None: "tok")
    monkeypatch.setattr(W.time, "sleep", lambda _s: None)       # pas de pause entre requêtes simulées
    return c


def steam_fetch(wished, items):
    def fetch(url, headers=None):
        if "GetWishlist" in url:
            return {"response": {"items": [{"appid": a, "date_added": 100 + a} for a in wished]}}
        return {"response": {"store_items": items}}
    return fetch


def item(appid, name, final=None, orig=None, pct=0):
    it = {"appid": appid, "name": name}
    if final is not None:
        it["best_purchase_option"] = {"final_price_in_cents": str(final), "original_price_in_cents": str(orig or final),
                                      "discount_pct": pct}
    return it


def test_steam_sync_stores_prices_and_prunes(con):
    W._save(con, "steam", "999", "Ancien")
    n = W.sync_steam(con, fetch=steam_fetch([1, 2], [item(1, "Hades", 1225, 2450, 50), item(2, "Bientôt")]))
    assert n == 2
    rows = {r["name"]: r for r in con.execute("SELECT * FROM wishlist")}
    assert set(rows) == {"Hades", "Bientôt"}            # « Ancien » n'est plus souhaité
    h = rows["Hades"]
    assert (h["price"], h["regular"], h["discount"], h["currency"]) == (1225, 2450, 50, "EUR")
    assert rows["Bientôt"]["price"] == -1


def test_gog_sync(con):
    def fetch(url, headers=None):
        if url == W.GOG_WISHLIST:
            assert headers["Authorization"] == "Bearer tok"
            return {"wishlist": {"123": True}}
        if url.endswith("/prices?countryCode=FR"):
            return {"_embedded": {"prices": [{"currency": {"code": "EUR"}, "basePrice": "2000 EUR", "finalPrice": "1000 EUR"}]}}
        return {"title": "Cyberpunk", "links": {"product_card": "https://www.gog.com/game/cp"}}
    assert W.sync_gog(con, fetch=fetch) == 1
    r = con.execute("SELECT * FROM wishlist").fetchone()
    assert (r["name"], r["price"], r["regular"], r["discount"]) == ("Cyberpunk", 1000, 2000, 50)


def test_groups_merge_stores_and_pick_cheapest(con):
    W._save(con, "steam", "1", "Hades™", price=2450, regular=2450, cur="EUR")
    W._save(con, "gog", "2", "Hades", price=1999, regular=2450, discount=18, cur="EUR")
    W._save(con, "itch", "https://d.itch.io/h", "Hades")
    con.execute("INSERT INTO games (source, ext_id, name) VALUES ('steam', '5', 'Hades')")
    (g,) = W.wishlist_groups(con)
    assert len(g["entries"]) == 3 and g["best"]["source"] == "gog" and g["discount"] == 18 and g["owned"]
    assert g["entries"][-1]["source"] == "itch"        # sans prix : en dernier


def test_sort_and_format(con):
    W._save(con, "steam", "1", "B", price=500, regular=1000, discount=50, cur="EUR")
    W._save(con, "steam", "2", "A", price=900, regular=900, cur="EUR")
    names = lambda how: [g["name"] for g in W.sort_groups(W.wishlist_groups(con), how)]
    assert names("name") == ["A", "B"] and names("discount") == ["B", "A"] and names("price") == ["B", "A"]
    assert W.format_price(1225, "EUR") == "12,25 €" and W.format_price(1225, "USD") == "$12.25"


ITCH_PAGE = ('<link rel="next" href="?page=2"/>' if False else '') + "".join(
    f'<div class="game_cell"><a href="https://dev.itch.io/{s}" class="title game_link">{t}</a></div>'
    for s, t in (("one", "Game &amp; One"), ("two", "Two")))


def test_itch_collection_id():
    assert W.itch_collection_id("https://itch.io/c/5000/stuff") == "5000"
    assert W.itch_collection_id(" 42 ") == "42"
    assert W.itch_collection_id("https://example.com/c/5") is None


def test_itch_sync_paginates_and_prunes(con):
    W.set_itch_collection(con, "https://itch.io/c/5000/stuff")
    W._save(con, "itch", "https://dev.itch.io/old", "Old")
    pages = {"https://itch.io/c/5000/discoveries": '<link rel="next" href="?page=2"/>' + ITCH_PAGE,
             "https://itch.io/c/5000/discoveries?page=2": '<a class="game_title" href="https://dev.itch.io/three">Three</a>'}
    assert W.sync_itch(con, fetch=lambda url, h=None: pages.get(url, "")) == 3
    assert {r["name"] for r in con.execute("SELECT name FROM wishlist")} == {"Game & One", "Two", "Three"}


def test_itch_sync_keeps_games_when_last_page_announces_a_missing_next(con):
    import urllib.error
    W.set_itch_collection(con, "5000")
    page = '<link rel="next" href="?page=2"/>' + ITCH_PAGE

    def fetch(url, h=None):
        if "page=" in url:
            raise urllib.error.HTTPError(url, 404, "nf", {}, None)
        return page
    assert W.sync_itch(con, fetch=fetch) == 2


def test_itch_private_collection_and_unset(con):
    import urllib.error
    W.set_itch_collection(con, "9")
    def nf(url, h=None):
        raise urllib.error.HTTPError(url, 404, "nf", None, None)
    with pytest.raises(W.WishlistError):
        W.sync_itch(con, fetch=nf)
    with pytest.raises(W.WishlistError):
        W.set_itch_collection(con, "nonsense")
    W._save(con, "itch", "u", "X")
    W.set_itch_collection(con, "")                       # on oublie la collection : ses jeux partent
    assert con.execute("SELECT COUNT(*) FROM wishlist").fetchone()[0] == 0


def test_release_labels(con):
    import time
    future = int(time.time()) + 86400 * 30
    e = lambda **k: {"price": -1, "release": 0, "release_text": "", **k}
    from i18n import tr
    assert W.release_label(e(release=future)) != "" and "Q4" not in W.release_label(e(release=future))
    assert W.release_label(e(release_text="Q4 2026")) == tr("Releases {date}", date="Q4 2026")
    assert W.release_label(e(release_text="Coming soon")) == tr("Coming soon")
    assert W.release_label(e(release=future, price=1999)) == ""      # un prix : rien à annoncer
    assert W.release_label(e(release=1000)) == ""                    # sortie passée, sans prix


def test_steam_and_gog_release_parsing(con):
    assert W.parse_steam_release({"release": {"steam_release_date": 1800000000}}) == (1800000000, "")
    assert W.parse_steam_release({"release": {"custom_release_date_message": "Q4 2026"}}) == (0, "Q4 2026")
    assert W.parse_steam_release({"is_coming_soon": True}) == (0, "Coming soon")
    assert W.parse_gog_release("2027-03-12T00:00:00+0100") > 0 and W.parse_gog_release(None) == 0
    W.sync_steam(con, fetch=steam_fetch([5], [{"appid": 5, "name": "Futur", "release": {"steam_release_date": 4102444800}}]))
    r = con.execute("SELECT * FROM wishlist").fetchone()
    assert r["price"] == -1 and r["release"] == 4102444800


def test_free_to_play(con):
    from i18n import tr
    W.sync_steam(con, fetch=steam_fetch([570, 7], [{"appid": 570, "name": "Dota 2", "is_free": True},
                                                  {"appid": 7, "name": "Payant", "best_purchase_option": {"final_price_in_cents": "999"}}]))
    rows = {r["name"]: dict(r) for r in con.execute("SELECT * FROM wishlist")}
    assert rows["Dota 2"]["price"] == 0 and W.price_label(rows["Dota 2"]) == tr("Free to play")
    assert W.price_label(rows["Payant"]) == "9,99 €"
    gog = {**rows["Dota 2"], "source": "gog"}
    assert W.price_label(gog) == tr("Free")


def test_tags_sync_filter_and_counts(con):
    W._TAGNAMES.clear()
    W._TAGNAMES.update({1: "RPG", 2: "Co-op"})
    W.sync_steam(con, fetch=steam_fetch([1, 2], [{"appid": 1, "name": "A", "tagids": [1, 2]},
                                                {"appid": 2, "name": "B", "tagids": [1]}]))
    W._save(con, "gog", "9", "A", tags="RPG,Fantasy")           # même jeu sur GOG : tags réunis
    W._save(con, "itch", "https://d.itch.io/c", "C", tags="rpg,Indie")
    groups = W.wishlist_groups(con)
    counts = dict(W.tag_counts(groups))
    assert counts["RPG"] == 3 and counts["Co-op"] == 1 and counts["Fantasy"] == 1
    assert [g["name"] for g in W.filter_groups(groups, tags={"RPG", "Co-op"})] == ["A"]
    assert {g["name"] for g in W.filter_groups(groups, "b", {"RPG"})} == {"B"}
    W._TAGNAMES.clear()


def test_itch_genre_attached_to_game():
    page = ('<a class="game_title" href="https://d.itch.io/a">A</a><div class="game_cell"><div class="game_genre">Strategy</div></div>'
            '<a class="title game_link" href="https://d.itch.io/b">B</a><div class="game_genre">Action</div>')
    games, _ = W.parse_itch_collection(page)
    assert games == [("https://d.itch.io/a", "A", "Strategy", "", "", ""),
                     ("https://d.itch.io/b", "B", "Action", "", "", "")]


def test_itch_thumbnail_attached_by_url():
    page = ('<div class="game_cell"><a class="thumb_link game_link" href="https://d.itch.io/a"><img data-lazy_src="https://img.itch.zone/a.png"/></a></div>'
            '<a class="title game_link" href="https://d.itch.io/a">A</a>')
    (g,), _ = W.parse_itch_collection(page)
    assert g[3] == "https://img.itch.zone/a.png"       # l'image précède le titre : le lien l'y rattache


def test_covers(con, tmp_path, monkeypatch):
    from core import covers
    monkeypatch.setattr(covers, "covers_dir", lambda: tmp_path)
    W.sync_steam(con, fetch=steam_fetch([1], [{"appid": 1, "name": "A"}]))
    (img,) = W.wishlist_covers_todo(con)
    assert img.startswith("https://") and "|" in img               # repli header.jpg
    assert W.download_cover(img, fetch=lambda u, h=None: b"X" if u.endswith("header.jpg") else (_ for _ in ()).throw(OSError())) == b"X"
    f = W.wishlist_cover_file(img)
    f.parent.mkdir(parents=True)
    f.write_bytes(b"x")
    assert W.wishlist_covers_todo(con) == []
    g = W.wishlist_groups(con)[0]
    assert W.group_image(g) == img


def test_demo_links(con):
    W.sync_steam(con, fetch=steam_fetch([1, 2], [
        {"appid": 1, "name": "Avec", "related_items": {"demo_appid": [77]}}, {"appid": 2, "name": "Sans"}]))
    rows = {r["name"]: r["demo_url"] for r in con.execute("SELECT name, demo_url FROM wishlist")}
    assert rows == {"Avec": "https://store.steampowered.com/app/77/", "Sans": "-"}
    gs = {g["name"]: W.group_demo(g) for g in W.wishlist_groups(con)}
    assert gs == {"Avec": "https://store.steampowered.com/app/77/", "Sans": ""}


def test_gog_demo_found_in_catalog(con):
    cat = {"products": [{"id": "5", "title": "Inscryption", "genres": [], "tags": [], "coverVertical": "https://i/x.jpg"},
                        {"id": "6", "title": "Inscryption Demo", "storeLink": "https://www.gog.com/game/inscryption_demo"}]}
    tags, image, demo = W.fetch_gog_tags("5", "Inscryption", fetch=lambda u, h=None: cat)
    assert demo == "https://www.gog.com/game/inscryption_demo" and image.endswith("_product_card_v2_thumbnail_271.jpg")
    assert W.fetch_gog_tags("5", "Autre", fetch=lambda u, h=None: {"products": cat["products"][:1]})[2] == "-"
    assert W.fetch_gog_tags("9", "X", fetch=lambda u, h=None: cat) == ("", "", "")


def test_steam_image_prefers_hashed_assets():
    it = {"assets": {"asset_url_format": "steam/apps/9/${FILENAME}?t=1", "library_capsule": "abc/library_capsule.jpg",
                     "header": "def/header.jpg"}}
    urls = W.steam_image(it, 9).split("|")
    assert urls[0] == W.ASSETS + "steam/apps/9/abc/library_capsule.jpg?t=1"
    assert urls[1].endswith("/steam/apps/9/library_600x900.jpg") and len(urls) == 4
    assert W.steam_image({}, 9).split("|")[0].endswith("library_600x900.jpg")      # sans assets : anciennes adresses


def test_demo_only_filter(con):
    W._save(con, "steam", "1", "A", demo="https://store.steampowered.com/app/2/")
    W._save(con, "steam", "3", "B", demo="-")
    gs = W.wishlist_groups(con)
    assert [g["name"] for g in W.filter_groups(gs, demo_only=True)] == ["A"]
    assert len(W.filter_groups(gs)) == 2


def test_sort_by_release(con):
    now = 1_000_000
    W._save(con, "steam", "1", "Passé récent", release=now - 100)
    W._save(con, "steam", "2", "Passé ancien", release=now - 9000)
    W._save(con, "steam", "3", "Bientôt", release=now + 100)
    W._save(con, "steam", "4", "Plus tard", release=now + 5000)
    W._save(con, "steam", "5", "Trimestre", release_text="Q4 2026")
    W._save(con, "steam", "6", "Inconnu")
    names = [g["name"] for g in W.sort_groups(W.wishlist_groups(con), "release", now=now)]
    assert names == ["Bientôt", "Plus tard", "Trimestre", "Passé récent", "Passé ancien", "Inconnu"]


def test_demo_in_library(con):
    con.execute("INSERT INTO games (source, ext_id, name) VALUES ('steam', '77', 'X Demo')")
    con.execute("INSERT INTO games (source, ext_id, name, store_url) VALUES ('heroic', '1', 'Y Demo', "
                "'https://www.gog.com/game/y_demo')")
    owned = W.owned_demo_keys(con)
    assert W.demo_in_library("https://store.steampowered.com/app/77/", owned)
    assert not W.demo_in_library("https://store.steampowered.com/app/78/", owned)
    assert W.demo_in_library("https://www.gog.com/en/game/y_demo", owned)       # avec ou sans préfixe de langue
    assert not W.demo_in_library("-", owned) and not W.demo_in_library("", owned)


def _gog_search(title, final="10.00", base="20.00", cur="EUR"):
    return {"products": [{"id": 9, "title": title, "storeLink": "https://www.gog.com/en/game/x",
                          "price": {"finalMoney": {"amount": final, "currency": cur},
                                    "baseMoney": {"amount": base, "currency": cur}}}]}


def test_compare_prices_adds_other_store_without_polluting(con):
    W._save(con, "steam", "1", "Hades", price=2450, regular=2450, cur="EUR")
    seen = []

    def fetch(url, headers=None):
        seen.append(url)
        return _gog_search("Hades") if "catalog.gog.com" in url else {"items": []}
    assert W.compare_prices(con, fetch=fetch, delay=0) == 2          # GOG et Epic : Steam y est déjà
    (g,) = W.wishlist_groups(con)
    assert [e["source"] for e in g["entries"]] == ["gog", "steam"] and g["best"]["source"] == "gog"
    assert g["entries"][0]["listed"] == 0 and g["discount"] == 50
    n = len(seen)
    assert W.compare_prices(con, fetch=fetch, delay=0) == 0 and len(seen) == n   # rien à refaire avant le délai


def test_compare_exact_title_only_and_miss_remembered(con):
    W._save(con, "steam", "1", "Hades", price=2450, regular=2450, cur="EUR")
    W.compare_prices(con, fetch=lambda u, h=None: _gog_search("Hades II"), delay=0)
    (g,) = W.wishlist_groups(con)
    assert [e["source"] for e in g["entries"]] == ["steam"]                  # « Hades II » n'est pas « Hades »
    assert con.execute("SELECT COUNT(*) FROM wishlist WHERE source='gog' AND listed=0").fetchone()[0] == 1
    assert W.compare_prices(con, fetch=lambda u, h=None: _gog_search("Hades II"), delay=0) == 0


def test_compare_drops_orphans_and_listing_upgrades(con):
    W._save(con, "steam", "1", "Hades", price=2450, regular=2450, cur="EUR")
    W.compare_prices(con, fetch=lambda u, h=None: _gog_search("Hades"), delay=0)
    W._save(con, "gog", "9", "Hades", price=900, regular=2000, cur="EUR")    # il est ensuite souhaité sur GOG
    assert con.execute("SELECT listed FROM wishlist WHERE source='gog'").fetchone()[0] == 1
    con.execute("DELETE FROM wishlist WHERE listed=1")                         # plus souhaité nulle part
    W.compare_prices(con, fetch=lambda u, h=None: {"products": [], "items": []}, delay=0)
    assert con.execute("SELECT COUNT(*) FROM wishlist").fetchone()[0] == 0


def test_steam_search_price(con):
    r = W.find_steam_price("Hades", "FR", "EUR", fetch=lambda u, h=None: {"items": [
        {"id": 5, "name": "Hades", "price": {"currency": "EUR", "initial": 2450, "final": 1225}}]})
    assert r == ("5", "https://store.steampowered.com/app/5/", 1225, 2450, 50)
    assert W.find_steam_price("Hades", "FR", "EUR", fetch=lambda u, h=None: {"items": [
        {"id": 5, "name": "Hades", "price": {"currency": "USD", "initial": 1, "final": 1}}]}) is None


def test_strictly_best(con):
    W._save(con, "steam", "1", "Egal", price=1000, regular=1000, cur="EUR")
    W._save(con, "gog", "2", "Egal", price=1000, regular=1000, cur="EUR")
    W._save(con, "steam", "3", "Seul", price=500, regular=500, cur="EUR")
    W._save(con, "steam", "4", "Nette", price=900, regular=900, cur="EUR")
    W._save(con, "gog", "5", "Nette", price=700, regular=900, cur="EUR")
    W._save(con, "itch", "https://d.itch.io/n", "Nette")                   # sans prix : ne compte pas
    res = {g["name"]: W.strictly_best(g) for g in W.wishlist_groups(con)}
    assert res["Egal"] is None and res["Seul"] is None
    assert res["Nette"]["source"] == "gog"


def test_compare_searches_every_new_game_regardless_of_limit(con):
    for i in range(5):
        W._save(con, "steam", str(i), f"Jeu {i}", price=100, regular=100, cur="EUR")
    assert W.compare_prices(con, fetch=lambda u, h=None: {"products": []}, limit=2, delay=0) == 10   # GOG + Epic


def test_compare_bad_request_does_not_block_the_store(con):
    import urllib.error
    W._save(con, "steam", "1", "Titre refusé", price=100, regular=100, cur="EUR")
    W._save(con, "steam", "2", "Hades", price=100, regular=100, cur="EUR")

    def fetch(url, headers=None):
        if "Titre" in url:
            raise urllib.error.HTTPError(url, 400, "bad", None, None)
        return _gog_search("Hades")
    assert W.compare_prices(con, fetch=fetch, delay=0) == 4            # 2 jeux × (GOG, Epic)
    got = {r["name"]: r["price"] for r in con.execute("SELECT name, price FROM wishlist WHERE source='gog'")}
    assert got == {"Titre refusé": -1, "Hades": 10 * 100}


def test_itch_release_parsing_and_fill(con):
    page = '<td>Release date</td><td><abbr title="29 February 2024 @ 22:00 UTC"><span></span> Feb 29, 2024</abbr></td>'
    assert W.parse_itch_release(page) == 1709244000
    assert W.parse_itch_release('<td>Published</td><td><abbr title="1 March 2023 @ 08:05 UTC">') > 0
    assert W.parse_itch_release("<td>Status</td>") == 0
    W._save(con, "itch", "https://d.itch.io/a", "A", "https://d.itch.io/a")
    W._save(con, "itch", "https://d.itch.io/b", "B", "https://d.itch.io/b")
    pages = {"https://d.itch.io/a": page, "https://d.itch.io/b": "<td>Status</td>"}
    assert W.fill_itch_releases(con, fetch=lambda u, h=None: pages[u], delay=0) == 2
    got = {r["name"]: (r["release"], r["release_text"]) for r in con.execute("SELECT * FROM wishlist")}
    assert got == {"A": (1709244000, ""), "B": (0, "-")}
    assert W.fill_itch_releases(con, fetch=lambda u, h=None: 1 / 0, delay=0) == 0      # rien à redemander
    assert W.release_label({"price": -1, "release": 0, "release_text": "-"}) == ""


def test_gog_release_filled_for_priced_games(con):
    W._save(con, "gog", "7", "Beat Cop", "https://www.gog.com/game/beat_cop", price=139, regular=1399, cur="EUR")
    def fetch(url, headers=None):
        if url == W.GOG_WISHLIST:
            return {"wishlist": {"7": True}}
        if "/prices" in url:
            return {"_embedded": {"prices": [{"currency": {"code": "EUR"}, "basePrice": "1399 EUR", "finalPrice": "139 EUR"}]}}
        if "catalog" in url:
            return {"products": []}
        return {"title": "Beat Cop", "release_date": "2017-03-30T15:55:00+0200", "links": {}}
    W.sync_gog(con, fetch=fetch)
    assert con.execute("SELECT release FROM wishlist WHERE ext_id='7'").fetchone()[0] > 0


def test_gog_catalog_release_fallback(con):
    cat = {"products": [{"id": "5", "title": "BG2", "releaseDate": "2013.11.15"}]}
    assert W.gog_catalog_release("5", "BG2", fetch=lambda u, h=None: cat) > 0
    assert W.gog_catalog_release("6", "BG2", fetch=lambda u, h=None: cat) == 0


EPIC_OFFER = {"title": "Hades", "productSlug": "hades", "releaseDate": "2019-12-10T11:00:00.000Z",
              "keyImages": [{"type": "Thumbnail", "url": "https://cdn1.epicgames.com/t.jpg"},
                            {"type": "OfferImageTall", "url": "https://cdn1.epicgames.com/tall.jpg"}],
              "price": {"totalPrice": {"discountPrice": 1225, "originalPrice": 2450, "currencyCode": "EUR"}},
              "tags": [{"name": "Action", "groupName": "genre"}, {"name": "Windows", "groupName": "platform"}]}


def test_epic_offer_parsing():
    title, url, price, regular, disc, cur, rel, rtext, tags, image = W.parse_epic_offer(EPIC_OFFER, "EUR")
    assert (title, price, regular, disc, cur, tags) == ("Hades", 1225, 2450, 50, "EUR", "Action")
    assert url.endswith("/p/hades") and rel > 0 and rtext == ""
    assert image.startswith("https://cdn1.epicgames.com/tall.jpg?") and "w=120" in image
    soon = W.parse_epic_offer({**EPIC_OFFER, "releaseDate": "2099-01-01T00:00:00.000Z"}, "USD")
    assert soon[2] == -1 and soon[6:8] == (0, "Coming soon")       # autre devise : pas de prix ; date fictive


def test_epic_unreleased_game_is_not_free():
    """Epic annonce un prix de 0 pour un jeu pas encore sorti : ce n'est pas « Gratuit »."""
    free = {"discountPrice": 0, "originalPrice": 0, "currencyCode": "EUR"}
    soon = W.parse_epic_offer({**EPIC_OFFER, "releaseDate": "2099-01-01T00:00:00.000Z",
                               "price": {"totalPrice": free}}, "EUR")
    assert soon[2:6] == (-1, -1, 0, "") and soon[7] == "Coming soon"
    dated = W.parse_epic_offer({**EPIC_OFFER, "releaseDate": "2098-06-01T00:00:00.000Z",
                                "price": {"totalPrice": free}}, "EUR")
    assert dated[2] == -1 and dated[6] > 0                       # vraie date future : pas gratuit non plus
    paid = {"discountPrice": 1999, "originalPrice": 1999, "currencyCode": "EUR"}
    fake = W.parse_epic_offer({**EPIC_OFFER, "releaseDate": "2098-06-01T00:00:00.000Z",
                               "price": {"totalPrice": paid}}, "EUR")
    assert fake[2:6] == (-1, -1, 0, "")                          # prix factice non nul : masqué aussi
    out = W.parse_epic_offer({**EPIC_OFFER, "price": {"totalPrice": free}}, "EUR")
    assert out[2] == 0                                           # déjà sorti et gratuit : « Gratuit »


def test_epic_sync(con, monkeypatch):
    monkeypatch.setattr(W, "epic_session", lambda: "tok")
    W._save(con, "epic", "ns:old", "Ancien")
    seen = {}

    def fetch(url, headers=None):
        seen.update(headers)
        return {"data": {"Wishlist": {"wishlistItems": {"elements": [
            {"offerId": "o1", "namespace": "ns", "offer": EPIC_OFFER}]}}}}
    assert W.sync_epic(con, fetch=fetch) == 1
    assert seen["Cookie"] == "EPIC_EG1=tok"
    assert [r["name"] for r in con.execute("SELECT name FROM wishlist")] == ["Hades"]


def test_epic_error_never_empties_the_list(con, monkeypatch):
    monkeypatch.setattr(W, "epic_session", lambda: "tok")
    W._save(con, "epic", "ns:o1", "Hades")
    with pytest.raises(W.WishlistError):
        W.sync_epic(con, fetch=lambda u, h=None: {"errors": [{}], "data": {"Wishlist": {"wishlistItems": None}}})
    assert con.execute("SELECT COUNT(*) FROM wishlist").fetchone()[0] == 1


def test_epic_session_expired_and_absent(tmp_path, monkeypatch):
    import json as _j
    from core import platform
    monkeypatch.setattr(platform, "legendary_dirs", lambda: [tmp_path])
    assert W.epic_session() is None
    (tmp_path / "user.json").write_text(_j.dumps({"access_token": "x", "expires_at": "2000-01-01T00:00:00.000Z"}))
    with pytest.raises(W.WishlistError):
        W.epic_session()
    (tmp_path / "user.json").write_text(_j.dumps({"access_token": "x", "expires_at": "2999-01-01T00:00:00.000Z"}))
    assert W.epic_session() == "x"


def test_find_epic_price():
    data = {"data": {"Catalog": {"searchStore": {"elements": [
        {**EPIC_OFFER, "title": "Hades II", "id": "z", "namespace": "n"}, {**EPIC_OFFER, "id": "i", "namespace": "n"}]}}}}
    r = W.find_epic_price("Hades", "FR", "EUR", fetch=lambda u, h=None: data)
    assert r[0] == "n:i" and r[2:] == (1225, 2450, 50)


def test_store_filter_ignores_comparison_prices(con):
    W._save(con, "steam", "1", "A", price=100, regular=100, cur="EUR")
    W._save(con, "gog", "2", "A", price=90, regular=90, cur="EUR", listed=0)     # prix relevé seulement
    W._save(con, "gog", "3", "B", price=90, regular=90, cur="EUR")
    gs = W.wishlist_groups(con)
    assert [g["name"] for g in W.filter_groups(gs, store="gog")] == ["B"]
    assert [g["name"] for g in W.filter_groups(gs, store="steam")] == ["A"]
    assert len(W.filter_groups(gs)) == 2


def test_markdown_export_lists_stores_prices_and_escapes(con):
    W._save(con, "steam", "1", "A | B", "https://store.steampowered.com/app/1", price=1999, cur="EUR",
            discount=20, demo="https://store.steampowered.com/demo")
    W._save(con, "gog", "2", "A | B", "https://www.gog.com/a", price=2499, cur="EUR", listed=0)
    W._save(con, "itch", "3", "Zeta")
    md = W.wishlist_markdown(W.sort_groups(W.wishlist_groups(con), "name"), now=0)
    rows = [l for l in md.splitlines() if l.startswith("| ") and "---" not in l][1:]
    assert len(rows) == 2 and rows[0].startswith("| A \\| B |") and rows[1].startswith("| Zeta |")
    assert "[Steam](<https://store.steampowered.com/app/1>)" in rows[0] and "(−20 %)" in rows[0]
    assert "*[GOG](<https://www.gog.com/a>)" in rows[0]          # simple prix de comparaison : en italique
    assert "(<https://store.steampowered.com/demo>)" in rows[0]


def test_markdown_export_marks_early_access(con):
    W._save(con, "steam", "1", "Alpha")
    W._save(con, "steam", "2", "Beta")
    W._set_early_access(con, "steam", "1", True)
    md = W.wishlist_markdown(W.sort_groups(W.wishlist_groups(con), "name"), now=0)
    assert f"| Alpha ({W.tr('Early Access')}) |" in md and "| Beta |" in md


def test_markdown_export_empty():
    assert "|" not in W.wishlist_markdown([], now=0)


def test_itch_price_tags_read_from_cells():
    page = ('<div class="game_title"><a class="title game_link" href="https://d.itch.io/a">A</a>'
            '<div title="Pay $5 or more" class="price_tag meta_tag"><div class="price_value">$5.99</div></div>'
            '<div class="sale_tag">-20%</div></div>'
            '<div class="game_title"><a class="title game_link" href="https://d.itch.io/b">B</a></div>')
    games, _ = W.parse_itch_collection(page)
    assert [(g[4], g[5]) for g in games] == [("$5.99", "-20%"), ("", "")]


def test_itch_price_parsing():
    assert W.parse_itch_price("$5.99") == (599, "USD")
    assert W.parse_itch_price("$10") == (1000, "USD")
    assert W.parse_itch_price("€4,99") == (499, "EUR")
    assert W.parse_itch_price("$1,000") == (100000, "USD")
    assert W.itch_price("", "", "EUR") == (0, 0, 0, "EUR")                  # sans étiquette : prix libre
    assert W.itch_price("$8", "-50%", "EUR") == (800, 1600, 50, "USD")
    assert W.itch_price("???", "", "EUR") == (-1, -1, 0, "")               # illisible : prix inconnu


def test_itch_sync_counts_pay_what_you_want(con):
    W.set_itch_collection(con, "5000")
    page = ('<a class="title game_link" href="https://d.itch.io/free">Free</a>'
            '<div class="game_title"><a class="title game_link" href="https://d.itch.io/paid">Paid</a>'
            '<div class="price_value">$3</div></div>')
    W.sync_itch(con, fetch=lambda url, h=None: page if url.endswith("/discoveries") else "")
    rows = {r["name"]: r for r in con.execute("SELECT * FROM wishlist")}
    assert (rows["Free"]["price"], rows["Free"]["currency"]) == (0, "EUR")
    assert (rows["Paid"]["price"], rows["Paid"]["currency"]) == (300, "USD")
    assert W.price_label(dict(rows["Free"])) == W.tr("Pay what you want")
    (free,) = [g for g in W.wishlist_groups(con) if g["name"] == "Free"]
    assert free["best"]["price"] == 0                                       # compté dans le tri par prix


def test_web_export_embeds_data_safely(con):
    import json, re
    from core import wishlist_web as WW
    W._save(con, "steam", "620", "Evil </script><script>alert(1)</script>", "https://store.steampowered.com/app/620/",
            price=969, regular=969, cur="EUR")
    W._save(con, "gog", "n:evil", "Evil </script><script>alert(1)</script>", "", price=500, cur="EUR", listed=0)
    W._save(con, "itch", "https://d.itch.io/f", "Free", "https://d.itch.io/f", price=0, regular=0, cur="EUR")
    html = WW.wishlist_html(W.sort_groups(W.wishlist_groups(con)), now=0, proxy="https://p.dev/?url={url}")
    assert html.count("</script>") == 2                          # le nom du jeu ne referme pas la balise
    data = json.loads(re.search(r'<script id="data" type="application/json">(.*?)</script>', html, re.S)[1])
    assert data["proxy"] == "https://p.dev/?url={url}" and data["currency"] == "EUR"
    evil, free = data["games"]
    assert evil["name"].startswith("Evil </script>")
    ids = {e["source"]: e["id"] for e in evil["entries"]}
    assert ids == {"steam": "620", "gog": ""}                   # seul un identifiant numérique s'actualise
    assert free["entries"][0]["id"] == "" and free["entries"][0]["price"] == 0


def test_pdf_export_paginates_and_links(con, tmp_path):
    pytest.importorskip("cairo")
    from core import wishlist_pdf as WP
    W._save(con, "steam", "1", "Hades", "https://store.steampowered.com/app/1/", price=2450, cur="EUR",
            demo="https://store.steampowered.com/app/2/")
    W._save(con, "gog", "2", "Hades", "https://www.gog.com/h'q", price=1999, cur="EUR", listed=0)
    for i in range(60):
        W._save(con, "itch", f"https://d.itch.io/{i}", f"Game {i}", f"https://d.itch.io/{i}", price=0, cur="EUR")
    out = tmp_path / "w.pdf"
    pages = WP.write_pdf(W.sort_groups(W.wishlist_groups(con)), out, now=0)
    data = out.read_bytes()
    assert data.startswith(b"%PDF") and pages >= 3                   # 61 jeux : plusieurs pages A4
    assert WP._link_attr("https://www.gog.com/h'q") == "uri='https://www.gog.com/h%27q'"


@pytest.mark.parametrize("when", [{"release": 4_000_000_000}, {"release_text": "À déterminer"}])
def test_compare_hides_prices_of_unreleased_games(con, when):
    W._save(con, "steam", "1", "Soon", **when)
    W._save(con, "epic", "ns:1", "Soon", "https://e/p/soon", 0, 899, 899, 0, "EUR", listed=0)
    W.compare_prices(con, fetch=lambda u, h=None: {}, delay=0)
    epic = next(e for g in W.wishlist_groups(con) for e in g["entries"] if e["source"] == "epic")
    assert epic["price"] == -1 and W.price_label(epic) == W.release_label(epic) != ""


@pytest.mark.parametrize("display", ["date_year", "date_quarter", "date_month", "date_full"])
def test_steam_approximate_release_date(display):
    stamp = 4_000_000_000       # octobre 2096
    rel, text = W.parse_steam_release({"release": {"steam_release_date": stamp, "coming_soon_display": display}})
    label = W.release_label({"price": -1, "release": rel, "release_text": text}, now=0)
    assert "2096" in label
    full = "02/10/" in label or "-10-02" in label
    assert full == (display == "date_full")
    assert W.release_label({"price": -1, "release": rel, "release_text": text}, now=stamp + 1) == ""


def test_web_export_can_sort_by_release_date(con):
    from core.wishlist_web import games_data, wishlist_html
    W._save(con, "steam", "1", "Dated", release=4_000_000_000)
    W._save(con, "steam", "2", "Undated", release_text="Coming soon")
    W._save(con, "steam", "3", "Unknown")
    games = {g["name"]: (g["date"], g["undated"]) for g in games_data(W.wishlist_groups(con))}
    assert games == {"Dated": (4_000_000_000, False), "Undated": (0, True), "Unknown": (0, False)}
    assert '["release", "Release date"]' in wishlist_html(W.wishlist_groups(con))


def test_itch_sync_keeps_release_dates_already_read(con):
    W.set_itch_collection(con, "5000")
    page = '<a class="game_title" href="https://dev.itch.io/one">One</a>'
    fetch = lambda url, h=None: page if "/c/" in url else ""
    W.sync_itch(con, fetch=fetch)
    con.execute("UPDATE wishlist SET release=1564490400, release_text=''")
    W.sync_itch(con, fetch=fetch)
    assert con.execute("SELECT release FROM wishlist").fetchone()[0] == 1564490400


def test_early_access_from_itch_page_reaches_the_web_export(con):
    from core.wishlist_web import games_data
    W.set_itch_collection(con, "5000")
    listing = '<a class="game_title" href="https://dev.itch.io/one">One</a>'
    game = ('<div class="game_info_panel_widget"><table><tr><td>Status</td>'
            '<td><a href="#">In development</a></td></tr></table></div>')
    W.sync_itch(con, fetch=lambda url, h=None: listing if "/c/" in url else game)
    groups = W.wishlist_groups(con)
    assert groups[0]["early_access"] and games_data(groups)[0]["early"]
