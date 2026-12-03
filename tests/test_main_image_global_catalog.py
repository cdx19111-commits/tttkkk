"""Global catalog: every shop sees every usable white source."""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dev" / "main-image-service"))
sys.path.insert(0, str(ROOT))

import catalog  # noqa: E402


def _db(tmp_path):
    path = tmp_path / "gallery.db"
    conn = sqlite3.connect(path)
    conn.executescript("""
        create table image_assets(
          id text, model_id text, model_name text, model_dir text,
          display_color text, standard_color text, color text,
          local_path text, width integer, height integer, sha256 text,
          brand_name text, display_brand text, brand_dir text,
          category text, asset_kind text, quality_level text
        );
        create table douyin_gallery_items(
          item_id text, source_path text, name text, extension text,
          local_path text, width integer, height integer
        );
    """)
    rows = [
        ("a1", "apple_iphone11", "苹果 iPhone 11", "iphone11", "黑色", "黑色", "黑色",
         "assets/a1.png", 800, 800, "sha1", "Apple", "", "Apple", "phone", "white", "A"),
        ("a2", "xiaomi_k80", "Redmi K80 曜石黑", "k80", "曜石黑", "曜石黑", "曜石黑",
         "assets/a2.png", 800, 800, "sha2", "Redmi", "", "Redmi", "phone", "white", "B"),
        ("a3", "apple_ipad10", "苹果 iPad 10", "ipad10", "银色", "银色", "银色",
         "assets/a3.png", 800, 800, "sha3", "Apple", "", "Apple", "tablet", "white", "B"),
        ("a4", "huawei_watch5", "华为 WATCH 5", "watch5", "黑色", "黑色", "黑色",
         "assets/a4.png", 800, 800, "sha4", "华为", "", "华为", "watch", "white", "B"),
        ("a5", "apple_iphonex", "苹果 iPhone X", "iphonex", "黑色", "黑色", "黑色",
         "assets/a5.png", 800, 800, "sha5", "Apple", "", "Apple", "phone", "white", "X"),
    ]
    conn.executemany("insert into image_assets values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.execute(
        "insert into douyin_gallery_items values (?,?,?,?,?,?,?)",
        ("i1", "抖音主图/shop-a/手机/苹果/iPhone 11/苹果_iPhone 11.png",
         "苹果_iPhone 11.png", "png", "douyin_main_images/shop-a/iphone11.png", 1080, 1080),
    )
    conn.commit()
    conn.close()
    return path


def test_english_categories_map_to_templates():
    assert catalog._template_for("phone", "apple") == ("ios_phone", "phone")
    assert catalog._template_for("tablet", "apple") == ("tablet", "tablet")
    assert catalog._template_for("tablet", "xiaomi") == ("tablet", "tablet")
    assert catalog._template_for("watch", "huawei") == ("watch", "watch")
    assert catalog._template_for("laptop", "lenovo") == ("laptop", "laptop")


def test_every_shop_gets_global_catalog_and_synthetic_outputs(tmp_path):
    db = _db(tmp_path)

    shop_a = catalog.load_shop_targets("shop-a", db)
    shop_b = catalog.load_shop_targets("shop-b", db)

    # Phone B and X assets are excluded; phone A + tablet B + watch B remain.
    assert {t.key for t in shop_a} == {"apple:iphone11", "apple:ipad10", "huawei:watch5"}
    assert {t.key for t in shop_a} == {t.key for t in shop_b}
    assert len(shop_a) == 3
    assert len(shop_b) == 3

    apple_phone = next(t for t in shop_a if t.key == "apple:iphone11")
    assert apple_phone.model_name == "iPhone 11"
    assert apple_phone.template_key == "ios_phone"
    assert apple_phone.existing.source_path.startswith("抖音主图/shop-a/")

    ipad = next(t for t in shop_a if t.key == "apple:ipad10")
    assert ipad.template_key == "tablet"
    assert ipad.category == "tablet"

    watch = next(t for t in shop_a if t.key == "huawei:watch5")
    assert watch.template_key == "watch"
    assert watch.category == "watch"

    # Shop B has no imported items, but still gets every model with a synthetic location.
    for target in shop_b:
        assert target.existing.item_id.startswith("manual:")
        assert target.existing.source_path.startswith("抖音主图/shop-b/")


def test_sub_brand_does_not_get_parent_prefix():
    from types import SimpleNamespace
    from server import display_model_name
    redmi = SimpleNamespace(model_name="Redmi K80", brand_label="小米", brand="xiaomi")
    redmi_cn = SimpleNamespace(model_name="红米 K80", brand_label="小米", brand="xiaomi")
    iqoo = SimpleNamespace(model_name="iQOO 12", brand_label="vivo", brand="vivo")
    assert display_model_name(redmi) == "Redmi K80"
    assert display_model_name(redmi_cn) == "红米 K80"
    assert display_model_name(iqoo) == "iQOO 12"


def test_brand_parentheses_do_not_duplicate_model_brand():
    assert catalog._brand_display_name("荣耀（honor）") == "荣耀"
    assert catalog._strip_brand_prefix("荣耀 8X Max", "荣耀") == "8X Max"
    assert catalog._strip_brand_prefix("荣耀 50", "荣耀") == "50"
    assert catalog._brand_display_name("小米（xiaomi）") == "小米"
