"""Small, safe theme system for per-company Kramo appearance settings."""
import re
DEFAULT_PALETTE = {"bg":"#e9edef","card":"#f1f3f4","ink":"#25313b","mute":"#65727d","line":"#d9dfe3","primary":"#496b83","side":"#edf0f2"}
PRESETS = {
"dark":{"label":"Темний","description":"Темна робоча поверхня для тривалої роботи та слабкого освітлення.","colors":{"bg":"#1c232b","card":"#252e38","ink":"#e6edf3","mute":"#aab7c4","line":"#3a4652","primary":"#70a9cf","side":"#202a34"}},
"grey":{"label":"Сірий","description":"Нейтральна приглушена тема без різкого білого фону.","colors":DEFAULT_PALETTE.copy()},
"white":{"label":"Білий","description":"Класична світла тема з чистими поверхнями.","colors":{"bg":"#f7f8fa","card":"#ffffff","ink":"#1f2937","mute":"#667085","line":"#e5e7eb","primary":"#3157d5","side":"#f0f2f5"}},
"mint":{"label":"М’ятний","description":"М’які зеленуваті відтінки для спокійного інтерфейсу.","colors":{"bg":"#eaf3ef","card":"#f2f8f5","ink":"#20372f","mute":"#62776d","line":"#d1e2d8","primary":"#287b62","side":"#deeee5"}},
}
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

def _luminance(color):
    channels = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
    linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast(first, second):
    light, dark = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


def _ensure_text_contrast(foreground, backgrounds, minimum, candidates):
    if min(_contrast(foreground, background) for background in backgrounds) >= minimum:
        return foreground
    return max(candidates, key=lambda candidate: min(_contrast(candidate, bg) for bg in backgrounds))


def normalize_palette(value, fallback=None):
    fallback = fallback or DEFAULT_PALETTE
    value = value if isinstance(value, dict) else {}
    result = {}
    for key, default in DEFAULT_PALETTE.items():
        candidate = value.get(key, fallback.get(key, default))
        result[key] = candidate.lower() if isinstance(candidate, str) and HEX_RE.fullmatch(candidate) else fallback.get(key, default)
    text_surfaces = [result["bg"], result["card"], result["side"]]
    result["ink"] = _ensure_text_contrast(result["ink"], text_surfaces, 4.5, ["#111827", "#f9fafb"])
    result["mute"] = _ensure_text_contrast(result["mute"], [result["bg"], result["card"]], 3.0, ["#475569", "#64748b", "#94a3b8", "#cbd5e1"])
    return result
def normalize_theme_config(config):
    config = config if isinstance(config, dict) else {}
    preset = config.get("preset", "grey")
    if preset not in PRESETS and preset != "custom": preset = "grey"
    base = PRESETS[preset]["colors"] if preset in PRESETS else DEFAULT_PALETTE
    palette = normalize_palette(config.get("palette"), fallback=base)
    if preset in PRESETS and not isinstance(config.get("palette"), dict): palette = base.copy()
    return {"preset":preset,"palette":palette}
COMPONENT_OVERRIDES = """
/* POS: adapt working surfaces while preserving semantic status colors. */
#sugg .box,.mbox,.tile,.product-row,.product-photo-empty,.pos-drawer,.cartbox,.totals,#q,.pos-shortcuts span,.tabs button,.den button,.qb button,#chips button{background-color:var(--card);color:var(--ink);border-color:var(--line)}
#sugg .sec{background:var(--pri-soft);color:var(--mute)}
#sugg .it.act,#sugg .it:hover,#cart tr.last td{background:var(--pri-soft)}
#sugg .box{border-color:var(--line)}
#cart th{background:var(--pri-soft);color:var(--mute)}
#cart input{background:var(--card);color:var(--ink);border-color:var(--line)}
.qb button:hover,#chips button:hover,.tabs button:hover,.den button:hover{background:var(--pri-soft)}
#chips button.on,.tabs button.on{background:var(--pri);color:var(--pri-text);border-color:var(--pri)}
#hold{background:var(--pri-soft);color:var(--ink);border-color:var(--line)}
.big,.pos-drawer b,.product-name,.product-price,.product-stock{color:var(--ink)}
.pos-hint,.product-meta,.supplier-empty,.dash-kicker,.dash-shortcuts-label,.dash-kpi-label,.dash-finance span,.dash-panel-head a,.dash-chart>div,.dash-chart b,.dash-workflow small,.dash-list-row,.dash-critical-row,.dash-move{color:var(--mute)}
.product-row{border-color:var(--line)}
.product-photo,.product-photo-empty{border-color:var(--line);background:var(--card)}
.supplier-offer,.dash-list-row,.dash-critical-row,.dash-move{border-color:var(--line)}
.dash-shortcuts a,.dash-workflow,.dash-quick a{background:var(--card);border-color:var(--line);color:var(--ink)}
.dash-shortcuts a:hover,.dash-workflow:hover,.dash-quick a:hover{background:var(--pri-soft);border-color:var(--line);color:var(--ink)}
.dash-workflow .symbol{background:var(--pri-soft);color:var(--pri)}
.dash-kpi strong,.dash-finance b,.dash-list-row b,.dash-critical-row b,.dash-move b{color:var(--ink)}
.dash-kpi.attention{background:var(--card)}

/* Shared theme coverage for the remaining operational pages and custom components. */
main{color:var(--ink)}
main h2,main h3,main h4{color:var(--ink)}
main .muted,main .helptext,.product-meta,.supplier-empty{color:var(--mute)}
main .card,main .table-wrap,main .grid>.card{background:var(--card);border-color:var(--line)}
main form.filter,main .products-filter{background:var(--card)!important;border-color:var(--line)!important}
main form.filter label,main .card form p>label{color:var(--ink)}
main input::placeholder,main textarea::placeholder{color:var(--mute);opacity:.8}
main input:disabled,main select:disabled,main textarea:disabled{background:var(--pri-soft);color:var(--mute)}
main .product-row{background:var(--card)!important;color:var(--ink);border-color:var(--line)!important;box-shadow:var(--sh)}
main .product-row.condition-used{background:color-mix(in srgb,#d97706 5%,var(--card))!important}
main .product-row.condition-refurbished{background:color-mix(in srgb,#2563eb 4%,var(--card))!important}
main .product-row.condition-incomplete{background:color-mix(in srgb,#dc2626 5%,var(--card))!important}
main .product-name,main .product-price,main .product-stock{color:var(--ink)}
main .product-photo,main .product-photo-empty{background:var(--card)!important;border-color:var(--line)!important}
main .supplier-offer{border-color:var(--line)}
main .condition-tag{border-color:var(--line)}
main .theme-choice,main .color-field,main .theme-preview,main .preview-card{background:var(--card);color:var(--ink);border-color:var(--line)}
main .theme-choice small,main .color-field small,main .preview-side{color:var(--mute)}
main .preview-top,main .preview-side{background:var(--side);border-color:var(--line)}
main .preview-action{background:var(--pri);color:var(--pri-text)}
main .design-intro{color:var(--mute)}

main fieldset.card,main pre{background:var(--card);color:var(--ink);border-color:var(--line)}
main legend{color:var(--ink)}
main .low,main tr.low td{background:color-mix(in srgb,var(--warn) 10%,var(--card))}
main .out,main tr.out td{background:color-mix(in srgb,var(--bad) 10%,var(--card))}
main .ovd{background:color-mix(in srgb,var(--bad) 10%,var(--card))!important;color:var(--ink)}
main .soon{background:color-mix(in srgb,var(--warn) 11%,var(--card))!important;color:var(--ink)}
main .tag.ok{background:var(--ok-soft);color:#126b3b}
main .tag.warn,main .tag.warning{background:var(--warn-soft);color:#7a5200}
main .tag.bad{background:var(--bad-soft);color:#8a2515}
main .tag.info{background:var(--pri-soft);color:var(--pri)}
main .table-wrap{border-color:var(--line)}
main .pos-heading p,main .pos-hint{color:var(--mute)}
main .mbox{background:var(--card)!important;color:var(--ink);border-color:var(--line)}
main .modal{color:var(--ink)}
main .tabs button,main .den button,main .qb button{background:var(--card);color:var(--ink);border-color:var(--line)}
main .tabs button.on,main #chips button.on{background:var(--pri);color:var(--pri-text);border-color:var(--pri)}
main .btn.gray{background:var(--pri-soft);color:var(--ink);border-color:var(--line)}
main .btn:not(.gray):not(.red):not(.green){background:var(--pri);color:var(--pri-text)}
main .btn:not(.gray):not(.red):not(.green):hover{background:var(--pri2)}
main .msg{background:var(--pri-soft);color:var(--ink);border-color:var(--line)}
main .msg.error{background:var(--bad-soft);color:#8a2515;border-left-color:var(--bad)}
main .msg.success{background:var(--ok-soft);color:#126b3b;border-left-color:var(--ok)}
main .msg.warning{background:var(--warn-soft);color:#7a5200;border-left-color:var(--warn)}
""".strip()


def theme_css_for_config(config):
    p = normalize_theme_config(config)["palette"]
    variables = {"--bg":p["bg"],"--card":p["card"],"--ink":p["ink"],"--mute":p["mute"],"--line":p["line"],"--pri":p["primary"],"--pri2":f'color-mix(in srgb,{p["primary"]} 86%,black)',"--side":p["side"],"--pri-text":("#111827" if _contrast("#111827", p["primary"]) >= _contrast("#ffffff", p["primary"]) else "#ffffff"),"--pri-soft":f'color-mix(in srgb,{p["primary"]} 13%,{p["card"]})',"--ring":f'0 0 0 3px color-mix(in srgb,{p["primary"]} 24%,transparent)'}
    css = ":root{" + ";".join(f"{k}:{v}" for k,v in variables.items()) + "}"
    return css + ("body{background:var(--bg)!important;color:var(--ink)!important}.top{background:var(--side)!important;color:var(--ink)!important;box-shadow:none;border-bottom:1px solid var(--line)}.top a,.top button{color:var(--ink)}.top .who{color:var(--mute)}.top .who i{background:var(--pri);color:var(--pri-text)}.sidebar{background:var(--side)!important;border-color:var(--line)}.sidebar a,.sidebar a.solo,.gh{color:var(--ink)}.gb a{color:var(--mute)}.grp.act>.gh{color:var(--pri)}.sidebar a.on,.sidebar a.solo.on{background:var(--pri);color:var(--pri-text)}.btn{color:var(--pri-text)}.btn.red,.btn.green{color:#fff}.gh:hover,.sidebar a:hover{background:var(--pri-soft)}.card,table,form.filter,main .dash-kpi,main .dash-panel,main .dash-shortcuts a{background:var(--card)!important;border-color:var(--line)}th{background:var(--pri-soft);color:var(--mute)}td,th{border-bottom-color:var(--line)}table tr:hover td{background:var(--pri-soft)}input,select,textarea{background:var(--card);color:var(--ink);border-color:var(--line)}.btn.gray{background:var(--pri-soft);color:var(--ink);box-shadow:inset 0 0 0 1px var(--line)}.msg{background:var(--pri-soft);color:var(--ink)}main .dash-workflow{background:var(--pri-soft);border-color:var(--line)}main .dash-workflow:hover{background:color-mix(in srgb,var(--pri) 18%,var(--card));border-color:var(--line)}main .dash-panel-head a,main .dash-kpi a{color:var(--pri)}") + COMPONENT_OVERRIDES
