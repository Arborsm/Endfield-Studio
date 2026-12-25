#ifndef PLUGINS_EFF_MOD_SWITCHER_SRC_TEST_PANEL_H_
#define PLUGINS_EFF_MOD_SWITCHER_SRC_TEST_PANEL_H_

#include <stdexcept>

#include "switcher_panel.h"

static void RunPanelTests() {
  using SwitcherCore::CleanPanelLabel;
  using SwitcherCore::CyclePanelValue;
  using SwitcherCore::SharedPanelIcon;
  using SwitcherCore::IsSafePanelImage;
  using SwitcherCore::LoadStudioPanel;
  using SwitcherCore::ModEntry;

  const auto root = fs::temp_directory_path() /
                    (L"eff_panel_test_" + std::to_wstring(GetCurrentProcessId()));
  fs::create_directories(root / L"ui" / L"icons");
  const auto file = root / L"studio_panel.json";
  const auto icon = root / L"ui" / L"icons" / L"a.jpg";
  // Only existence and confinement are checked here. GDI+ loads assets lazily.
  WriteFile(root / L"ui" / L"background.png", "bg");
  WriteFile(root / L"escape.png", "outside ui");
  WriteFile(root / L"ui" / L"data.dds", "unsupported");
  WriteFile(icon, "icon");

  ModEntry mod;
  mod.iniPath = root / L"mod.ini.off";
  auto& cycle = mod.switches.emplace_back();
  cycle.variable = "$style";
  cycle.section = "KeyStyle";
  cycle.values = {-1, 0, 0.5};
  cycle.defaultVal = 0;
  cycle.currentVal = -1;
  auto& flag = mod.switches.emplace_back();
  flag.variable = "$hat";
  flag.values = {0, 1};
  flag.defaultVal = 1;
  flag.direct = true;
  for (auto name : {"$r", "$g", "$b", "$size"}) {
    auto& slider = mod.sliders.emplace_back();
    slider.variable = name;
    slider.minimum = 0;
    slider.maximum = 2;
    slider.defaultVal = 1;
  }

  const std::string valid = R"({
    "version":1,"title":"外观 \u4E2D\ud834\udd1e","sourceKind":"efmi_ui_panel",
    "background":"ui/background.png",
    "tabs":[{"id":"tab","label":"服装","groups":[{"id":"group","label":"Group","items":[
      {"id":"a","label":"Style","variable":"$style","keySection":"KeyStyle","default":0,
       "options":[{"value":0,"label":"A","icon":"ui\/icons/a.jpg","uv":[0,0,0.5,1]},
                  {"value":5e-1,"label":"B"},{"value":-1,"label":"C"}],"type":"choice"},
      {"id":"b","type":"toggle","label":"Hat","variable":"$hat","default":1,
       "onValue":1,"offValue":0,"icon":"ui/icons/a.jpg"},
      {"id":"c","type":"color_rgb","label":"Tint","vars":["$r","$g","$b"],
       "defaults":[1,1,1],"min":0,"max":2},
      {"id":"d","type":"slider","label":"Size","variable":"$size",
       "min":0,"max":2,"default":1,"step":1e-2},
      {"id":"e","type":"reset","label":"Reset","variables":["$style","$hat","$size","$r"]}
    ]}]}]
  })";
  auto require = [](bool ok, const char* message) {
    if (!ok) throw std::runtime_error(message);
  };
  auto load = [&](const std::string& text) {
    WriteFile(file, text);
    return LoadStudioPanel(mod);
  };
  const auto panel = load(valid);
  require(panel && panel->title == L"外观 中\U0001D11E" &&
              panel->background == root / L"ui" / L"background.png",
          "panel: raw and escaped Unicode, paired surrogates and background");
  const auto& items = panel->tabs.at(0).groups.at(0).items;
  const auto& options = items.at(0).options;
  require(options.at(0).icon == icon && options[0].uv[2] == 0.5 &&
              options.at(1).value == 0.5 && options[1].uv[2] == 1 &&
              items.at(1).icon == icon && items.at(2).vars[1] == "$g" &&
              items.at(3).step == 0.01 && items.at(4).variables.at(2) == "$size",
          "panel: all widget kinds, fractional cycle and UV crop");
  require(IsSafePanelImage(root, icon) && !IsSafePanelImage(root, root / L"escape.png"),
          "panel: lazy image check confines paths to ui");
  fs::remove(icon);
  require(!IsSafePanelImage(root, icon) && !LoadStudioPanel(mod),
          "panel: reject images deleted since parse");
  WriteFile(icon, "icon");

  auto reject = [&](const std::string& before, const std::string& after) {
    auto changed = valid;
    changed.replace(changed.find(before), before.size(), after);
    if (load(changed)) throw std::runtime_error("panel accepted invalid replacement: " + after);
  };
  reject("\"version\":1", "\"version\":2");
  reject("\"version\":1", "\"version\":1.0");
  reject("\"version\":1", "\"version\":1,\"v\\u0065rsion\":1");
  reject("efmi_ui_panel", "other");
  reject("\"type\":\"toggle\"", "\"type\":\"script\"");
  reject("\"id\":\"b\"", "\"id\":\"a\"");
  reject("\"label\":\"Size\"", "\"script\":\"run\"");
  reject("Style\"", "\xc0\xaf\"");
  reject("Style\"", "line\nbreak\"");
  reject("\\ud834\\udd1e", "\\ud834");
  reject("\\ud834\\udd1e", "\\udc00");
  reject("Size", "bad\\x20");
  reject("Group", "\\u0000");
  reject("Group", "line\\nbreak");
  reject("Group", std::string(1025, 'x'));
  reject("\"value\":0", "\"value\":true");
  reject("\"value\":0", "\"value\":\"0\"");
  reject("\"value\":0", "\"value\":00");
  reject("\"value\":0", "\"value\":0.");
  reject("1e-2", "1e+");
  reject("1e-2", "1e400");
  reject("1e-2", "NaN");
  reject("1e-2", "0");
  reject("1e-2}", "1e-2,}");
  reject("KeyStyle", "KeyWrong");
  reject("$style", "$removed");
  reject("5e-1", "0");
  reject("5e-1", "0.6");
  reject(",{\"value\":-1,\"label\":\"C\"}", "");
  reject("\"offValue\":0", "\"offValue\":1");
  reject("\"onValue\":1", "\"onValue\":2");
  reject("\"default\":0", "\"default\":-1");
  reject("[0,0,0.5,1]", "[0,0,1.1,1]");
  reject("[0,0,0.5,1]", "[0,0,0,1]");
  reject("[0,0,0.5,1]", "[0,0,1]");
  reject(R"("icon":"ui\/icons/a.jpg",)", "");
  reject("\"$g\"", "\"$r\"");
  reject("\"$g\"", "\"$hat\"");
  mod.sliders[1].type = "int";
  require(!load(valid), "panel: a discrete integer control cannot be an RGB channel");
  mod.sliders[1].type = "float";
  reject("[1,1,1]", "[1,1]");
  reject("[1,1,1]", "[1,1,0.5]");
  reject("\"max\":2", "\"max\":3");
  reject("\"$size\"", "\"$hat\"");
  reject("\"$size\",\"$r\"", "\"$size\",\"$dead\"");
  for (auto path : {"ui/../escape.png", "ui/.. /escape.png", "ui/\\u002e./escape.png",
                    "ui/..\\\\escape.png", "escape.png", "C:/escape.png", "//server/ui/bg.png",
                    "ui/background.png:alt.png", "ui/data.dds", "ui/missing.png"}) {
    reject("ui/background.png", path);
  }
  require(!load(valid + "{}") && !load(valid.substr(0, valid.size() - 1)),
          "panel: reject trailing data and truncated JSON");
  auto padded = valid;
  padded.resize(512 * 1024, ' ');
  require(load(padded).has_value() && !load(padded + " "), "panel: 512 KiB file limit");

  auto choice = items.front();
  require(!panel->canvas && SharedPanelIcon(choice) == &choice.options[0] &&
              CyclePanelValue(choice, 0, -1) == -1 && CyclePanelValue(choice, -1, 1) == 0 &&
              CyclePanelValue(items[1], 1, -1) == 0 && CyclePanelValue(items[1], 0, 1) == 1,
          "panel: v1 choices fold when just one representative icon exists");
  for (auto& option : choice.options) {
    option.icon = icon;
    option.uv = choice.options[0].uv;
  }
  require(SharedPanelIcon(choice) == &choice.options[0], "panel: one image and UV fold");
  choice.options[1].uv = {0.5, 0, 1, 1};
  require(!SharedPanelIcon(choice), "panel: distinct atlas crops remain separate");
  choice.options[1].uv = choice.options[0].uv;
  choice.options[1].icon = panel->background;
  require(!SharedPanelIcon(choice), "panel: distinct icons remain separate");
  for (auto& option : choice.options) option.icon.clear();
  require(!SharedPanelIcon(choice), "panel: text-only options have no representative image");
  require(CleanPanelLabel(L"cheongsam_panel_mode") == L"Cheongsam Panel" &&
              CleanPanelLabel(L"Coat by abc_123") == L"Coat by abc_123" &&
              CleanPanelLabel(L"作者_衣服") == L"作者_衣服",
          "panel: present clean variable names without changing authored titles");

  const std::string layout = R"({
    "width":1600,"height":800,"aspectRatio":2,
    "layers":[{"id":"front","kind":"image","rect":[0,0,1,1],"image":"ui/icons/a.jpg"},
              {"id":"back","kind":"image","rect":[-0.25,0,1.5,1],"image":"ui/background.png",
               "uv":[0.6,0,0.4,1],"zOrder":-2,"opacity":0.75}],
    "hotspots":[{"id":"a","variable":"$style","keySection":"KeyStyle","default":0,
      "label":"$swapvar_toggle_gauze_layer_mode","rect":[0,0,0.5,1],"values":[0.5,0,-1],
      "slotImage":"ui/background.png","hoverImage":"ui/icons/a.jpg","offValue":-1,
      "icon":"ui/icons/a.jpg","iconRect":[0.1,0.2,0.3,0.4],"uv":[0.75,0,0.25,1],
      "stateIcons":{"5e-1":{"image":"ui/icons/a.jpg","uv":[0.5,0,0.5,1]}},
      "valueLabels":{"-1":"Off","0":"Default","0.5":"Alt"}},
      {"id":"b","variable":"$hat","label":"Hat","values":[0,1],"rect":[0.5,0,0.5,0.1],"default":1}],
    "widgets":[{"type":"slider","id":"size","variable":"$size","label":"Size",
                "rect":[0.5,0.1,0.5,0.1],"min":0,"max":2,"default":1,"trackImage":"ui/icons/a.jpg"},
               {"type":"color_rgb","id":"color","label":"Tint","vars":["$r","$g","$b"],
                "min":0,"max":2,"defaults":[1,1,1],"rect":[0.5,0.2,0.4,0.8],
                "hueRect":[0.9,0.2,0.1,0.8]}]
  })";
  auto withCanvas = [&](const std::string& canvas) {
    return load("{\"canvas\":" + canvas + "," + valid.substr(1));
  };
  const auto original = withCanvas(layout);
  require(original && original->canvas && original->canvas->aspectRatio == 2 &&
              original->canvas->layers.at(0).id == "back" && original->canvas->layers[0].opacity == 0.75 &&
              original->canvas->layers[0].uv[2] == 0.4 && original->canvas->layers[1].opacity == 1,
          "canvas: stable layer order, normalized width UV and alpha");
  const auto& spot = original->canvas->hotspots.at(0);
  require(spot.icon == icon && spot.hoverImage == icon && spot.slotImage == panel->background &&
              spot.stateIcons.at(0.5).image == icon && spot.valueLabels.at(-1) == L"Off" &&
              spot.iconRect->at(1) == 0.2 && spot.label == L"Gauze Layer" && spot.offValue == -1,
          "canvas: state-specific art, labels, slot placement and disabled value");
  const auto& binary = original->canvas->hotspots.at(1);
  require(CyclePanelValue(spot, -1, 1) == 0.5 && CyclePanelValue(spot, 0.5, -1) == -1 &&
              CyclePanelValue(spot, 0, -1) == 0.5 && CyclePanelValue(spot, 0, 1) == -1 &&
              CyclePanelValue(binary, 0, -1) == 1 && CyclePanelValue(binary, 1, 1) == 0,
          "canvas: left and right hotspot clicks use supplied cycle order with wraparound");
  require(original->canvas->widgets.at(0).trackImage == icon &&
              original->canvas->widgets.at(1).hueRect->at(0) == 0.9 &&
              original->canvas->widgets[1].vars[2] == "$b", "canvas: slider and color geometry");

  auto fallback = [&](const std::string& before, const std::string& after) {
    auto changed = layout;
    changed.replace(changed.find(before), before.size(), after);
    const auto result = withCanvas(changed);
    if (!result || result->canvas || result->tabs[0].groups[0].items[0].options[1].value != 0.5)
      throw std::runtime_error("canvas: expected intact v1 fallback for " + after);
  };
  fallback("1600", "1600.0");
  fallback("800", "0");
  fallback("\"aspectRatio\":2", "\"aspectRatio\":1.95");
  fallback("\"width\":1600", "\"width\":1600,\"width\":1600");
  fallback("\"zOrder\":-2", "\"zOrder\":0.5");
  fallback("\"opacity\":0.75", "\"opacity\":1.1");
  fallback("[-0.25,0,1.5,1]", "[-0.26,0,1.5,1]");
  fallback("[0.6,0,0.4,1]", "[0.6,0,1,1]");
  fallback("[0.1,0.2,0.3,0.4]", "[0,0,0,1]");
  fallback("[0.9,0.2,0.1,0.8]", "[0.9,0.2,0.1,1.1]");
  fallback("[0,0,0.5,1]", "[0,0,1e999,1]");
  fallback("[0,0,0.5,1]", "[0,0,true,1]");
  fallback("KeyStyle", "KeyUnused");
  fallback("$hat", "$dead");
  fallback("$size", "$style");
  fallback("$g", "$r");
  fallback("\"default\":0", "\"default\":-1");
  fallback("\"offValue\":-1", "\"offValue\":2");
  fallback("[0.5,0,-1]", "[0.5,0,0]");
  fallback("[0.5,0,-1]", "[0,-1]");
  fallback("\"5e-1\"", "\"3\"");
  fallback("\"0.5\":\"Alt\"", "\"0.0\":\"Alt\"");
  fallback("\"-1\":\"Off\"", "\" -1\":\"Off\"");
  fallback("\"id\":\"b\"", "\"id\":\"a\"");
  fallback("\"label\":\"Hat\"", R"("script":[null,true,{"x":"},]"}])");
  for (auto field : {"slotImage", "hoverImage", "icon", "trackImage", "image"}) {
    const auto key = std::string("\"") + field + "\":\"ui/";
    fallback(key, key + "../");
  }
  fallback(R"("5e-1":{"image":"ui/icons/a.jpg")", R"("5e-1":{"image":"ui/../escape.png")");
  const auto missing = withCanvas("null");
  require(missing && !missing->canvas, "canvas: invalid optional value does not discard tabs");
  const std::string minimal = R"({"width":1,"height":1,"aspectRatio":1,"layers":[],"widgets":[],
    "hotspots":[{"id":"hat","rect":[0,0,0.5,1],"variable":"$hat","label":"Hat",
                 "values":[0,1],"default":1})";
  const auto lone = withCanvas(minimal + "]}");
  require(lone && !lone->canvas, "canvas: a lone hotspot cannot enable original view");
  const auto alternate = minimal + R"(,{"id":"style","rect":[0.5,0,0.5,1],"label":"Style",
    "variable":"$style","keySection":"KeyStyle","values":[0,-1,0.5],"default":0}]})";
  const auto noArt = withCanvas(alternate);
  require(noArt && noArt->canvas, "canvas: two bound hotspots need no extra artwork");
  auto variants = [&](const std::string& entries) {
    return "{\"variants\":[" + entries + "]," + layout.substr(1);
  };
  auto variant = [](const std::string& variable, const std::string& value, const std::string& body) {
    return "{\"canvas\":" + body + ",\"variable\":\"" + variable + "\",\"value\":" + value + "}";
  };
  const auto alt = variant("$style", "-1", alternate);
  const auto dynamic = withCanvas(variants(alt));
  require(dynamic && dynamic->canvas, "canvas: accept full alternate layout before base fields");
  const auto& base = *dynamic->canvas;
  auto active = [&]() -> const auto& { return SelectPanelCanvas(base, mod); };
  auto& state = mod.switches.front().currentVal;
  state = 0;
  require(&active() == &base, "canvas: default uses the base layout");
  state = CyclePanelValue(active().hotspots.at(0), state, 1);
  require(active().aspectRatio == 1 && active().layers.empty() && active().widgets.empty() &&
              active().hotspots.at(0).variable == "$hat" &&
              CyclePanelValue(active().hotspots[0], 1, 1) == 0,
          "canvas: click changes layout and rebinds the same hotspot index");
  state = CyclePanelValue(active().hotspots.at(1), state, -1);
  require(state == 0 && &active() == &base, "canvas: reverse click uses the alternate order");
  state = 0.5;
  require(&active() == &base, "canvas: unmatched non-default value uses the base layout");
  const auto multi = withCanvas(variants(alt + "," + variant("$style", "0.5", alternate)));
  require(multi && multi->canvas && SelectPanelCanvas(*multi->canvas, mod).width == 1,
          "canvas: refreshed fractional state selects the second variant");
  for (const auto& bad : {alt + "," + alt, alt + "," + variant("$hat", "0", alternate),
                          variant("$style", "0", alternate), variant("$style", "2", alternate),
                          variant("$size", "0", alternate), variant("$missing", "1", alternate),
                          variant("$style", "-1", variants(alt)), variant("$style", "-1", minimal + "]}")}) {
    const auto rejected = withCanvas(variants(bad));
    require(rejected && !rejected->canvas, "canvas: invalid variant falls back to intact tabs");
  }

  std::string choices;
  auto& domain = mod.switches.front().values;
  domain.clear();
  const auto first = valid.find("[{\"value\"");
  const auto end = valid.find("],\"type\":\"choice\"", first);
  auto withOptions = [&] { return valid.substr(0, first + 1) + choices + valid.substr(end); };
  for (int i = 0; i <= 128; ++i) {
    if (i) choices += ',';
    choices += "{\"value\":" + std::to_string(i) + ",\"label\":\"Item\"}";
    domain.push_back(i);
    if (i == 127) require(load(withOptions()).has_value(), "panel: 128 options are supported");
  }
  require(!load(withOptions()), "panel: reject oversized choice domain");

  // Distinct files count against the image budget, not references to an atlas.
  domain.pop_back();
  choices.clear();
  for (int i = 0; i < 128; ++i) {
    auto name = "ui/" + std::to_string(i) + ".png";
    WriteFile(root / name, "icon");
    if (i) choices += ',';
    choices += "{\"value\":" + std::to_string(i) + ",\"label\":\"Item\",\"icon\":\"" + name + "\"}";
  }
  auto atlas = withOptions();
  atlas.replace(atlas.find("ui/icons/a.jpg"), std::string("ui/icons/a.jpg").size(), "ui/1.png");
  require(!load(atlas), "panel: background counts towards 128-image limit");
  atlas.replace(atlas.find("ui/background.png"), std::string("ui/background.png").size(), "ui/0.png");
  require(load(atlas).has_value(), "panel: repeated atlas references reuse image budget");
  fs::remove_all(root);
}

#endif  // PLUGINS_EFF_MOD_SWITCHER_SRC_TEST_PANEL_H_
