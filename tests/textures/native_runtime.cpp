// Offline Unity boundary for exercising the production scan, loader and binding lifecycle.
#define NOMINMAX
#include <windows.h>
#include <cassert>
#include "workshop.h"
namespace Entry {
void Require(bool ok, const char* why) { Workshop::Check(ok, why); }
}  // namespace Entry
#include "prefetch.h"
namespace Entry::UiTextures {
struct Rect {
  float x, y, w, h;
};
struct Point {
  float x, y;
};
struct Node {
  std::string name;
  Node* source = nullptr;
  Node* replaced = nullptr;
  bool visible = true, alive = true;
  float x = 0, y = 0, z = 1, opacity = 1, inherited = 1, tint = 1;
  bool clipped = false;
  int mode = 0, order = 0;
  Rect uv{.1f, .8f, .5f, -.4f}, edges{3, 4, 5, 6};
  Point center{22.5f, 67.5f};
  float density = 125;
};
std::vector<void*> images, raws;
int enumerations = 0;
struct Ref {
  void* ptr = nullptr;
  static Ref Make(void* value, bool) { return {value}; }
  void* Get() const { return ptr; }
};
struct Api {
  enum Method {
    all,
    rawTexture,
    sprite,
    activeSprite,
    textureOf,
    parent,
    transform,
    setOverride,
    setTexture,
    visible,
    screenW,
    screenH,
    width,
    height,
    uv,
    border,
    pivot,
    ppu,
    rect,
    corners,
    color,
    renderer,
    culled,
    alpha,
    inheritedAlpha,
    depth,
    canvas,
    rootCanvas,
    worldCamera,
    renderMode,
    project
  };
  Ref imageType{&images}, rawType{&raws};
  void* texture = nullptr;
  void* vec3 = nullptr;
};
void* il2cpp_object_get_class(void*) { return nullptr; }
void* il2cpp_array_new(void*, int n) {
  assert(n == 4);
  static float buffer[8 + 12]{};
  return buffer;
}
void Log(const char*, ...) {}
namespace U {
Node* node(void* obj) { return static_cast<Node*>(obj); }
bool Alive(void* obj) { return obj && node(obj)->alive; }
std::string Name(void* obj) { return node(obj)->name; }
std::vector<void*> ReferenceArray(void* list) { return *static_cast<std::vector<void*>*>(list); }
void* Call(Api::Method method, void* obj, void** args = nullptr) {
  if (method == Api::all) {
    ++enumerations;
    return args[0];
  }
  assert(Alive(obj));
  auto& n = *node(obj);
  switch (method) {
    case Api::transform:
    case Api::renderer:
    case Api::canvas:
    case Api::rootCanvas:
    case Api::worldCamera:
    case Api::textureOf:
      return obj;
    case Api::corners: {
      float corners[] = {n.x, n.y, n.z, n.x, n.y + 40, n.z, n.x + 40, n.y + 40, n.z, n.x + 40, n.y, n.z};
      memcpy(static_cast<char*>(args[0]) + 32, corners, sizeof(corners));
      return nullptr;
    }
    case Api::parent:
      return nullptr;
    case Api::sprite:
      return n.source;
    case Api::rawTexture:
    case Api::activeSprite:
      return n.replaced ? n.replaced : n.source;
    case Api::setOverride:
    case Api::setTexture:
      n.replaced = node(args[0]);
      return nullptr;
    default:
      throw std::logic_error("unexpected call");
  }
}
template <class T, class M>
T Scalar(M method, void* obj = nullptr, void** args = nullptr) {
  if constexpr (std::is_same_v<T, Rect>) {
    if (method == Api::color) return {1, 1, 1, node(obj)->tint};
    if (method == Api::border) return node(obj)->edges;
    return method == Api::uv ? node(obj)->uv : Rect{0, 0, 90, 90};
  } else if constexpr (std::is_same_v<T, bool>) {
    return method == Api::culled ? node(obj)->clipped : node(obj)->visible;
  } else if constexpr (std::is_same_v<T, int>) {
    if (method == Api::depth) return node(obj)->order;
    if (method == Api::renderMode) return node(obj)->mode;
    return 90;
  } else if constexpr (std::is_same_v<T, float>) {
    if (method == Api::ppu) return node(obj)->density;
    return method == Api::alpha ? node(obj)->opacity : node(obj)->inherited;
  } else {
    if constexpr (std::is_same_v<T, Point>)
      if (method == Api::pivot) return node(obj)->center;
    assert(method == Api::project);
    T p = *static_cast<T*>(args[0]);
    p.x += 100;
    return p;
  }
}
}  // namespace U
struct Picture {
  Node decoded{""};
  Ref texture{&decoded}, sprite{&decoded};
  int w = 90, h = 90;
  static inline int count = 0;
  Picture() { ++count; }
  ~Picture() { --count; }
  void Load(const Api&, const Bytes& bytes, void*, bool, int, int) {
    Require(bytes.front() != '!', "test decoder rejected row");
    decoded.name = char(bytes.front());
  }
};
}  // namespace Entry::UiTextures
#include "runtime.h"
using namespace Entry::UiTextures;
int main() {
  ScreenQuad diamond{{{0, 20}, {20, 40}, {40, 20}, {20, 0}}};
  assert(diamond.Intersects(90, 90) && diamond.Contains({20, 20}) && !diamond.Contains({2, 2}));
  ScreenQuad outside{{{81, 100}, {100, 119}, {119, 100}, {100, 81}}};
  assert(!outside.Intersects(90, 90));
  auto root = fs::current_path() /
              ("lifecycle-" + std::to_string(GetCurrentProcessId()) + "-" + std::to_string(GetTickCount64()));
  assert(fs::create_directory(root));
  auto pack = root / "mods/.textures/daily";
  fs::create_directories(pack);
  std::string manifest = "[Mod]\nformat=1\nid=daily\nrevision=one\n";
  for (auto name : {std::string("back"), std::string("banner")}) {
    manifest +=
        "[Texture." + name + "]\nname=" + name + "\nscope=resource\nall=1\nwidth=90\nheight=90\ngroup=g\n";
    manifest += name == "back" ? "type=Sprite\nmaster=1\nborder=3.0,4,5,6\npivot=0.25,0.75\nppu=125\n"
                               : "type=RawImage\nmaster=0\nuv=0.10,0.80,0.50,-0.40\n";
    for (char n = '1'; n <= '3'; ++n) {
      const auto path = name + n + ".png";
      manifest += std::string("frame.") + n + "=" + path + "\n";
      std::ofstream(pack / path, std::ios::binary) << std::string(40, name == "banner" && n == '2' ? '!' : n);
    }
  }
  std::ofstream(pack / "texture.ini") << manifest;
  Api api;
  Node original{"back"}, other{"banner"}, external{"external"};
  Node first{"first", &original}, second{"second", &original}, banner{"raw", &other};
  images = {&first, &second};
  raws = {&banner};
  auto state = root / "state";
  auto tick = [&](int action = 0, bool apply = false) { Update(api, state, action, apply); };
  auto settle = [&]() {
    for (int i = 0; i < 16; ++i) {
      for (auto& job : prefetch.queue) job.second.data.wait();
      tick();
      if (!players.at("daily/g/g").loading) return;
      if (first.visible && banner.visible && first.replaced && banner.replaced && banner.replaced != &other)
        assert(first.replaced->name == banner.replaced->name);
    }
    assert(false);
  };
  Reload(root);
  banner.visible = false;
  first.inherited = 0;
  second.clipped = true;
  settle();
  assert(bindings.empty() && filtered == 2 && prefetch.queue.empty());
  first.inherited = 1;
  first.tint = 0;
  second.clipped = false;
  second.opacity = 0;
  settle();
  assert(bindings.empty() && !players.at("daily/g/g").visible);
  first.tint = second.opacity = 1;
  first.x = second.x = -100;
  settle();
  assert(bindings.empty() && filtered == 2);
  first.mode = second.mode = 1;
  first.z = second.z = -1;
  settle();
  assert(bindings.empty() && filtered == 2);
  first.z = second.z = 1;
  settle();
  assert(first.replaced && first.replaced == second.replaced && first.replaced->name == "1");
  auto partial = CheckRefresh("daily", "one", false);
  assert(partial.result == "partial" && partial.hits == 2 && partial.waiting == 1);
  assert(CheckRefresh("daily", "other", false).result == "stale");
  auto rival = rules.front();
  rival.pack = "daily2";
  rival.key = "daily2/b/back";
  rival.priority = -1;
  rules.push_back(rival);
  tick();
  auto blocked = CheckRefresh("daily2", "one", false);
  assert(blocked.result == "conflict" && blocked.blocked == 2 && !blocked.hits);
  assert(CheckRefresh("daily", "one", false).blocked == 0);
  rules.pop_back();
  players.erase(rival.key);
  second.order = 2;
  mouse = {.2f, .2f};
  tick(8);
  assert(candidates.size() == 2 && candidates.front().image.Get() == &second);
  assert(bounds[0] == 0 && bounds[2] == 40.f / 90);
  tick(12);
  second.clipped = true;
  tick(13);
  assert(candidates.empty() && !fs::exists(state / "picks") && first.replaced && !second.replaced);
  assert(!picking && !locked && pickMessage.find("Pick again") != std::string::npos);
  second.clipped = false;
  tick(8);
  tick(12);
  second.name = "reused";
  tick(10);
  assert(!fs::exists(state / "picks") && !picking);
  second.name = "second";
  tick(11);
  const int scans = enumerations;
  for (int i = 0; i < 8; ++i) Update(api, state, 0, false, false);
  assert(enumerations == scans && revisits == 8 && bindings.size() == 2);
  first.inherited = 0;
  Update(api, state, 0, false, false);
  assert(!first.replaced && second.replaced && tracked[0].size() == 1);
  first.inherited = 1;
  settle();
  assert(first.replaced && tracked[0].size() == 2);
  puts("PASS: loading revisits skip global discovery, stale Pick cannot switch targets");
  puts("PASS: culling, alpha, rotated bounds, projected camera, depth and hidden Pick rejection");
  banner.visible = true;
  settle();
  assert(banner.replaced && banner.replaced->name == "1");
  picking = locked = true;
  candidates = Scan(api);
  candidate = 0;
  assert(candidates.at(0).original.Get() == &original);
  assert(candidates.back().original.Get() == &other);
  tick(13);
  assert(!picking && !locked && candidates.empty());
  auto saved = fs::directory_iterator(state / "picks")->path();
  std::ifstream input(saved);
  std::string text((std::istreambuf_iterator<char>(input)), {});
  input.close();
  assert(text.find("\"exportRequested\":true") != std::string::npos);
  assert(text.find("\"name\":\"back\"") != std::string::npos);
  assert(text.find("\"textureWidth\":90") != std::string::npos);
  assert(text.find(R"("border":"3,4,5,6","pivot":[0.25,0.75],"ppu":125)") != std::string::npos);
  auto geometry = Scan(api);
  assert(geometry.size() == 3 && Matches(rules.front(), geometry.front()) &&
         Matches(rules.back(), geometry.back()));
  original.edges.w = 7;
  assert(!Matches(rules.front(), Scan(api).front()));
  original.edges.w = 5;
  original.center.y = 45;
  assert(!Matches(rules.front(), Scan(api).front()));
  original.center.y = 67.5f;
  original.density = 100;
  assert(!Matches(rules.front(), Scan(api).front()));
  original.density = 125;
  banner.uv.h = .4f;
  tick();
  assert(banner.replaced == &other && first.replaced);
  banner.uv.h = -.4f;
  settle();
  assert(banner.replaced != &other && banner.uv.h == -.4f);
  puts("PASS: asymmetric border, normalized pivot, PPU, negative UV, changed UV restore and rematch");
  auto& control = rules.front();
  players.at("daily/g/g").paused = true;
  assert(control.name == "back");
  control.control = true;
  control.spec["page"] = control.spec["control"] = "first";
  second.name = "first";
  tick();
  assert(observations.at(control.Identity()).ambiguous && !first.replaced && !second.replaced);
  second.name = "second";
  first.source = &external;
  tick();
  assert(observations.at(control.Identity()).changed);
  assert(Diagnostics("test").find("\"changed\":true") != std::string::npos);
  first.source = &original;
  control.spec["texturewidth"] = "92";
  tick();
  assert(observations.at(control.Identity()).changed);
  control.spec.erase("texturewidth");
  control.control = false;
  settle();
  puts(
      "PASS: Pick after replacement, original texture identity, export intent, ambiguous and changed "
      "controls");
  auto& player = players.at("daily/g/g");
  player.paused = false;
  tick(4);
  settle();
  assert(player.current == "3" && player.invalid.count("2"));
  auto fallback = CheckRefresh("daily", "one", false);
  assert(fallback.hits == 3 && fallback.failures == 1 && fallback.result == "applied");
  assert(first.replaced->name == "3" && banner.replaced->name == "3");
  Reload(root);
  tick(1);
  auto loading = CheckRefresh("daily", "one", false);
  assert(loading.result == "loading" && !loading.hits);
  settle();
  assert(CheckRefresh("daily", "one", false).result == "applied");
  assert(player.current == "3" && first.replaced->name == "3");
  tick(6);
  assert(!first.replaced && banner.replaced == &other && bindings.empty());
  Reload(root);
  tick(1);
  settle();
  assert(bindings.empty() && player.restored);
  assert(CheckRefresh("daily", "one", false).skipped == 3);
  tick(1, true);
  settle();
  assert(bindings.size() == 3);
  std::ofstream(pack / "texture.ini") << "[Mod]\nformat=99\n";
  bool rejected = false;
  try {
    Reload(root);
  } catch (const std::exception&) {
    rejected = true;
  }
  assert(rejected && bindings.size() == 3 && rules.size() == 2);
  std::ofstream(pack / "texture.ini") << manifest;
  first.source = &external;
  second.alive = false;
  banner.replaced = &external;
  tick();
  assert(!first.replaced && banner.replaced == &external && bindings.empty());
  first.source = &original;
  banner.replaced = nullptr;
  settle();
  assert(bindings.size() == 2);
  for (int n = 0; n < 20; ++n) {
    first.visible = banner.visible = false;
    tick();
    assert(tracked[0].empty() && tracked[1].empty());
    assert(bindings.empty() && staging.empty() && Picture::count == 0);
    first.visible = banner.visible = true;
    settle();
    assert(bindings.size() == 2 && Picture::count == 2);
    assert(first.replaced->name == banner.replaced->name);
  }
  std::ofstream(pack / "texture.ini")
      << "[Mod]\nformat=1\nid=daily\nrevision=two\n[Texture.back]\nname=back\ntype=Sprite\n"
         "scope=resource\nall=1\nwidth=90\nheight=90\nfile=@original\nitem.1=original\n";
  Reload(root);
  tick();
  assert(players.size() == 1 && !players.at("daily/b/back").loading);
  assert(bindings.empty() && !first.replaced && banner.replaced == &other && !Picture::count);
  assert(CheckRefresh("daily", "two", false).result == "skipped");
  assert(CheckRefresh("daily", "one", true).result == "stale");
  puts("PASS: explicit original fallback clears old group and releases pictures");
  fs::rename(pack, root / "disabled");
  Reload(root);
  tick();
  assert(players.empty() && bindings.empty() && !first.replaced && banner.replaced == &other);
  assert(CheckRefresh("daily", "two", true).result == "disabled");
  puts("PASS: per-revision refresh loading, partial, conflict, fallback, skip, stale and disabled");
  for (auto& item : prefetch.queue) item.second.data.wait();
  prefetch.Prune(revision);
  assert(prefetch.queue.empty() && !Picture::count);
  fs::create_directories(pack);
  {
    std::ofstream ini(pack / "texture.ini");
    ini << "[Mod]\nformat=1\nid=stress\nrevision=one\n[Texture.frames]\nname=back\ntype=Sprite\n"
           "scope=resource\nall=1\nwidth=90\nheight=90\nplayback=interval\ninterval_seconds=10\n";
    for (int i = 1; i <= 100; ++i) {
      auto file = std::to_string(i) + ".png";
      ini << "frame." << i << "=" << file << "\n";
      std::ofstream(pack / file, std::ios::binary) << std::string(40, char(40 + i));
    }
  }
  Reload(root);
  std::set<std::string> visited;
  size_t peakQueue = 0;
  int peakPictures = 0, closes = 0;
  auto start = GetTickCount64();
  for (int step = 0; step < 3600; ++step) {
    first.visible = step % 180 != 179;
    auto now = start + 500ULL * step;
    for (int retry = 0; retry < 4; ++retry) {
      for (auto& item : prefetch.queue) item.second.data.wait();
      Update(api, state, 0, false, retry == 0, now + retry * 150);
      peakQueue = std::max(peakQueue, prefetch.queue.size());
      peakPictures = std::max(peakPictures, Picture::count);
      if (!players.at("stress/b/frames").loading) break;
    }
    if (first.visible) {
      auto& p = players.at("stress/b/frames");
      assert(!p.loading && first.replaced && p.invalid.empty());
      assert(first.replaced->name.front() == char(40 + std::stoi(p.current)));
      visited.insert(p.current);
    } else {
      ++closes;
      assert(!first.replaced && !Picture::count && bindings.empty() && staging.empty() &&
             prefetch.queue.empty() && tracked[0].empty());
    }
  }
  assert(visited.size() == 100 && peakPictures <= 2 && peakQueue <= 2 && closes == 20);
  printf(
      "PASS: simulated 1800s, %zu frames, %d closes, peak queue %zu, peak retained pictures %d, final %d\n",
      visited.size(), closes, peakQueue, peakPictures, Picture::count);
  {
    DecodeBudget budget;
    assert(budget.Allows(16777216));
    budget.Begin(16777216);
    assert(!budget.Allows(1));
    budget.count = 1;
    budget.pixels = 1;
    budget.start -= std::chrono::milliseconds(5);
    assert(!budget.Allows(1));
  }
  constexpr int columnCount = 12;
  std::vector<Node> originals, controls;
  originals.reserve(columnCount);
  controls.reserve(columnCount);
  images.clear();
  raws.clear();
  {
    std::ofstream ini(pack / "texture.ini");
    ini << "[Mod]\nformat=1\nid=wide\nrevision=one\n";
    for (int i = 0; i < columnCount; ++i) {
      auto name = "col" + std::to_string(i);
      originals.push_back({name});
      controls.push_back({name, &originals.back()});
      images.push_back(&controls.back());
      ini << "[Texture." << name << "]\nname=" << name
          << "\ntype=Sprite\nscope=resource\nall=1\nwidth=90\nheight=90\ngroup=wide\nmaster=" << (i == 0)
          << '\n';
      for (int row : {1, 2}) {
        auto file = name + "-" + std::to_string(row) + ".png";
        ini << "frame." << row << '=' << file << '\n';
        std::ofstream(pack / file, std::ios::binary) << std::string(40, char('0' + row));
      }
    }
  }
  Reload(root);
  auto drain = [&](char expectedWhileLoading, char expectedWhenReady) {
    for (int i = 0; i <= columnCount * 2; ++i) {
      for (auto& task : prefetch.queue) task.second.data.wait();
      tick();
      auto& p = players.at("wide/g/wide");
      assert(decode.count <= 2 && prefetch.queue.size() <= 2 && Picture::count <= columnCount * 2);
      const auto expected = p.loading ? expectedWhileLoading : expectedWhenReady;
      for (auto& c : controls)
        assert(expected ? c.replaced && c.replaced->name.front() == expected : !c.replaced);
      if (!p.loading) return i;
    }
    assert(false);
    return -1;
  };
  assert(drain(0, '1') >= columnCount / 2 - 1);
  // Stable, paused or hidden groups need no periodic writes once saved.
  const auto progress = state / "progress/wide/g/wide.txt";
  auto savedAt = fs::last_write_time(progress) - std::chrono::hours(1);
  fs::last_write_time(progress, savedAt);
  savedAt = fs::last_write_time(progress);
  Update(api, state, 0, false, true, GetTickCount64() + 2500);
  assert(fs::last_write_time(progress) == savedAt);
  tick(4);
  assert(drain('1', '2') >= columnCount / 2 - 2);
  tick(3);
  assert(players.at("wide/g/wide").loading);
  Clear(api);
  for (auto& task : prefetch.queue) task.second.data.wait();
  prefetch.Prune(revision);
  for (auto& c : controls) assert(!c.replaced);
  assert(bindings.empty() && staging.empty() && prefetch.queue.empty() && Picture::count == 0);
  printf(
      "PASS: 12-column atomic switch, peak %zu decodes/update, cancel and release, unchanged progress not "
      "rewritten\n",
      peakDecodes);

  // V2 panel state, wheel candidate cycling, direct selection, and per-target restore toggle.
  {
    Node topOrig{"top_overlay"}, midOrig{"mid_banner"};
    Node topCtrl{"top_overlay", &topOrig};
    Node midCtrl{"mid_banner", &midOrig};
    topCtrl.order = 20;
    midCtrl.order = 10;
    images = {&topCtrl, &midCtrl};
    raws.clear();
    mouse = {10.f / 100.f, 10.f / 100.f};
    tick(8);
    assert(picking && !locked && candidates.size() == 2 && candidate == 0);
    assert(hover.find("[1/2] top_overlay") == 0);
    // Wheel down cycles live hover to occluded mid_banner before locking.
    tick(15);
    assert(candidate == 1 && hover.find("[2/2] mid_banner") == 0);
    // Lock keeps the wheel-selected candidate and exposes V2 candidate rows.
    tick(12);
    assert(locked && candidate == 1 && selectedName == "mid_banner");
    assert(panelState.find("S\t") == 0);
    assert(panelState.find("\nC\t0\ttop_overlay\t") != std::string::npos);
    assert(panelState.find("\nC\t1\tmid_banner\t") != std::string::npos);
    // Previous candidate (14) and direct candidate selection work.
    tick(14);
    assert(candidate == 0 && selectedName == "top_overlay");
    requestedCandidate = 1;
    tick(17);
    assert(candidate == 1 && selectedName == "mid_banner");
    tick(11);
    assert(!picking && !locked && candidates.empty());
    // Per-target restore toggle (action 6 twice restores then re-enables).
    assert(!players.at("wide/g/wide").restored);
    tick(6);
    assert(players.at("wide/g/wide").restored);
    tick(6);
    assert(!players.at("wide/g/wide").restored);
    puts("PASS: V2 panel state, wheel hover layer cycling, direct candidate select, per-target restore toggle");
  }

  assert(root.parent_path() == fs::current_path() && root.filename().wstring().find(L"lifecycle-") == 0);
  fs::remove_all(root);
  puts(
      "PASS: simulated Image/RawImage, shared hits, late column, atomic bad row, refresh, restore, invalid "
      "manifest, control reuse, 20 closes, disable");
}
