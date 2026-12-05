"""Small, safe theme system for per-company Kramo appearance settings."""
import re
DEFAULT_PALETTE = {"bg":"#e9edef","card":"#f1f3f4","ink":"#25313b","mute":"#65727d","line":"#d9dfe3","primary":"#496b83","side":"#edf0f2"}
PRESETS = {
"dark":{"label":"Темний","description":"Темна робоча поверхня для тривалої роботи та слабкого освітлення.","colors":{"bg":"#1c232b","card":"#252e38","ink":"#e6edf3","mute":"#aab7c4","line":"#3a4652","primary":"#70a9cf","side":"#202a34"}},
"grey":{"label":"Сірий","description":"Нейтральна приглушена тема без різкого білого фону.","colors":DEFAULT_PALETTE.copy()},
"white":{"label":"Білий","description":"Класична світла тема з чистими поверхнями.","colors":{"bg":"#f7f8fa","card":"#ffffff","ink":"#1f2937","mute":"#667085","line":"#e5e7eb","primary":"#3157d5","side":"#f0f2f5"}},
"mint":{"label":"М'ятний","description":"М'які зеленуваті відтінки для спокійного інтерфейсу.","colors":{"bg":"#eaf3ef","card":"#f2f8f5","ink":"#20372f","mute":"#62776d","line":"#d1e2d8","primary":"#287b62","side":"#deeee5"}},
}
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
def normalize_palette(value, fallback=None):
    fallback = fallback or DEFAULT_PALETTE
    value = value if isinstance(value, dict) else {}
    result = {}
    for key, default in DEFAULT_PALETTE.items():
        candidate = value.get(key, fallback.get(key, default))
        result[key] = candidate.lower() if isinstance(candidate, str) and HEX_RE.fullmatch(candidate) else fallback.get(key, default)
    return result
def normalize_theme_config(config):
    config = config if isinstance(config, dict) else {}
    preset = config.get("preset", "grey")
    if preset not in PRESETS and preset != "custom": preset = "grey"
    base = PRESETS[preset]["colors"] if preset in PRESETS else DEFAULT_PALETTE
    palette = normalize_palette(config.get("palette"), fallback=base)
    if preset in PRESETS and not isinstance(config.get("palette"), dict): palette = base.copy()
    return {"preset":preset,"palette":palette}
def theme_css_for_config(config):
    p = normalize_theme_config(config)["palette"]
    variables = {"--bg":p["bg"],"--card":p["card"],"--ink":p["ink"],"--mute":p["mute"],"--line":p["line"],"--pri":p["primary"],"--pri2":p["primary"],"--side":p["side"],"--pri-soft":f'color-mix(in srgb,{p["primary"]} 13%,{p["card"]})',"--ring":f'0 0 0 3px color-mix(in srgb,{p["primary"]} 24%,transparent)'}
    css = ":root{" + ";".join(f"{k}:{v}" for k,v in variables.items()) + "}"
    return css + ("body{background:var(--bg)!important;color:var(--ink)!important}.top{background:var(--side)!important;color:var(--ink)!important;box-shadow:none;border-bottom:1px solid var(--line)}.top a,.top button{color:var(--ink)}.top .who{color:var(--mute)}.top .who i{background:var(--pri);color:#fff}.sidebar{background:var(--side)!important;border-color:var(--line)}.sidebar a,.sidebar a.solo,.gh{color:var(--ink)}.gb a{color:var(--mute)}.grp.act>.gh{color:var(--pri)}.sidebar a.on,.sidebar a.solo.on{background:var(--pri);color:#fff}.gh:hover,.sidebar a:hover{background:var(--pri-soft)}.card,table,form.filter,main .dash-kpi,main .dash-panel,main .dash-shortcuts a{background:var(--card)!important;border-color:var(--line)}th{background:var(--pri-soft);color:var(--mute)}td,th{border-bottom-color:var(--line)}table tr:hover td{background:var(--pri-soft)}input,select,textarea{background:var(--card);color:var(--ink);border-color:var(--line)}.btn.gray{background:var(--pri-soft);color:var(--ink);box-shadow:inset 0 0 0 1px var(--line)}.msg{background:var(--pri-soft);color:var(--ink)}main .dash-workflow{background:var(--pri-soft);border-color:var(--line)}main .dash-workflow:hover{background:color-mix(in srgb,var(--pri) 18%,var(--card));border-color:var(--line)}main .dash-panel-head a,main .dash-kpi a{color:var(--pri)}")
