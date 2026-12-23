from app.shop_directory import SHOP_DIRECTORY as SHOPS


EXPECTED = {
    "129675602": "爱回收官方旗舰店",
    "25565842": "爱回收严选二手手机",
    "636781": "爱回收二手手机旗舰店",
    "7970406": "爱回收二手手机优选",
    "51165770": "爱回收严选二手优品",
    "25595926": "拍拍二手悦玥手机专卖店",
    "168976032": "拍拍严选手机优品",
    "5576543": "拍拍严选二手手机",
    "156450040": "拍拍二手数码",
    "208501840": "返航新生二手手机旗舰店",
}


def test_all_shop_names_match_business_table():
    assert {key: value["name"] for key, value in SHOPS.items()} == EXPECTED
