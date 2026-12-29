#pragma once
#include "workshop.h"
#include "visibility.h"
#include <mutex>
#include <tuple>
namespace Entry::UiTextures {
namespace W = Workshop;
using W::Player;
using W::Rule;
namespace fs = std::filesystem;
struct Binding {
  Ref image, original;
  std::shared_ptr<Picture> picture;
  bool raw = false;
  std::string key, stamp, identity;
  void* Current(const Api& api) const {
    return U::Call(raw ? api.rawTexture : api.activeSprite, image.Get());
  }
  bool Owns(const Api& api) const {
    return U::Alive(image.Get()) && Current(api) == (raw ? picture->texture : picture->sprite).Get();
  }
  void Clear(const Api& api) const {
    if (!Owns(api)) return;
    void* args[] = {raw && U::Alive(original.Get()) ? original.Get() : nullptr};
    U::Call(raw ? api.setTexture : api.setOverride, image.Get(), args);
  }
};
struct Target {
  Ref image, original;
  W::Quad uvValues{}, edges{}, pivot{}, ppu{};
  std::string name, page, path, texture, rect, uv;
  int w, h, textureWidth, textureHeight;
  float box[4]{};
  int depth = 0;
  bool raw, dynamic;
};
inline std::map<void*, Binding> bindings;
inline std::map<void*, Binding> staging;
inline std::vector<Rule> rules;
inline std::map<std::string, Player> players;
struct Observation {
  int matches = 0, blocked = 0, skipped = 0;
  bool changed = false, ambiguous = false;
  std::set<std::string> paths;
};
inline std::map<std::string, Observation> observations;
inline std::set<std::string> errors;
inline std::string selected;
inline std::mutex panelLock;
inline std::string panelText, panelState;
inline std::string requestedTarget;
inline int requestedCandidate = -1;
inline int hoverOffset = 0;
inline Point hoverAnchor{-1.f, -1.f};
inline int revision = 0, conflicts = 0;
inline std::set<std::string> failedGroups;
inline ULONGLONG lastUpdate = 0;
struct DecodeBudget {
  using Clock = std::chrono::steady_clock;
  Clock::time_point start{};
  size_t count = 0, pixels = 0, deferred = 0;
  bool Allows(size_t area) const {
    // A single large texture must still make progress. Unity LoadImage cannot be interrupted.
    return !count ||
           (count < 2 && pixels + area <= 4194304 && Clock::now() - start < std::chrono::milliseconds(4));
  }
  void Begin(size_t area) {
    if (!count++) start = Clock::now();
    pixels += area;
  }
};
inline DecodeBudget decode;
inline size_t peakDecodes = 0, totalDeferred = 0;
inline bool visibilityLimited = false;
inline size_t filtered = 0;
inline ULONGLONG discoveries = 0, revisits = 0;
inline std::vector<Ref> tracked[2];
inline void ForgetTargets() {
  for (auto& list : tracked) list.clear();
}
inline bool picking = false, locked = false;
inline std::atomic<bool> pickingRequested{false};
inline Point mouse{};
inline float bounds[4]{};
inline std::string hover, selectedName, pickMessage, pickMessageCode;
inline std::vector<Target> candidates;
inline size_t candidate = 0;
inline std::string SanitizeField(const std::string& text) {
  std::string out;
  out.reserve(text.size());
  for (unsigned char c : text) {
    if (c == '\t' || c == '\r' || c == '\n')
      out += ' ';
    else if (c >= 32)
      out += char(c);
  }
  return out;
}
inline std::string Json(const std::string& text) {
  std::string result = "\"";
  for (unsigned char c : text) {
    if (c == '\\' || c == '"') result += '\\';
    if (c >= 32) result += char(c);
  }
  return result + '"';
}
inline void Write(const fs::path& file, const std::string& content) {
  fs::create_directories(file.parent_path());
  auto tmp = file;
  tmp += L".tmp";
  std::ofstream stream(tmp, std::ios::binary);
  stream << content;
  stream.close();
  Require(bool(stream) && MoveFileExW(tmp.c_str(), file.c_str(), MOVEFILE_REPLACE_EXISTING),
          "state write failed");
}
inline std::string Describe(const Target& t) {
  return t.name + "  " + std::to_string(t.w) + " x " + std::to_string(t.h) +
         (t.raw ? " RawImage " : " Image ") + t.path + " / " + t.texture + " " +
         std::to_string(t.textureWidth) + "x" + std::to_string(t.textureHeight) + " " +
         (t.raw ? t.uv : t.rect) + (t.dynamic ? " [dynamic source: unavailable]" : "");
}
inline std::string GeometryJson(const Target& t) {
  if (t.raw) return {};
  char text[256];
  sprintf_s(text, R"(,"border":"%.9g,%.9g,%.9g,%.9g","pivot":[%.9g,%.9g],"ppu":%.9g)", t.edges[0], t.edges[1],
            t.edges[2], t.edges[3], t.pivot[0], t.pivot[1], t.ppu[0]);
  return text;
}
inline void Pick(const fs::path& state, bool exportRequested = false) {
  if (candidate >= candidates.size()) return;
  if (!U::Alive(candidates[candidate].image.Get()) || !U::Alive(candidates[candidate].original.Get())) {
    candidates.clear();
    candidate = 0;
    return;
  }
  auto& t = candidates[candidate];
  auto id = std::to_string(std::chrono::system_clock::now().time_since_epoch().count());
  Write(state / "picks" / (id + ".json"),
        "{\"id\":" + Json(id) + ",\"name\":" + Json(t.name) + ",\"page\":" + Json(t.page) + ",\"control\":" +
            Json(t.path) + ",\"scope\":\"control\",\"type\":" + Json(t.raw ? "RawImage" : "Sprite") +
            ",\"width\":" + std::to_string(t.w) + ",\"height\":" + std::to_string(t.h) +
            ",\"textureWidth\":" + std::to_string(t.textureWidth) + ",\"textureHeight\":" +
            std::to_string(t.textureHeight) + ",\"dynamic\":" + (t.dynamic ? "true" : "false") +
            ",\"exportRequested\":" + (exportRequested ? "true" : "false") + ",\"texture\":" +
            Json(t.texture) + ",\"rect\":" + Json(t.rect) + ",\"uv\":" + Json(t.uv) + GeometryJson(t) + "}");
  pickMessage = exportRequested ? "Open Studio > Recent picks to confirm the source and export."
                                : "Saved to Recent picks.";
  pickMessageCode = exportRequested ? "export" : "saved";
  picking = false;
  locked = false;
  candidates.clear();
  hoverOffset = 0;
}
inline void Reload(const fs::path& folder) {
  std::vector<Rule> next;
  std::set<std::string> packs;
  auto base = folder / L"mods/.textures";
  if (fs::is_directory(base))
    for (auto& dir : fs::directory_iterator(base)) {
      if (!dir.is_directory() || dir.path().filename().wstring().front() == L'.' ||
          !fs::exists(dir.path() / L"texture.ini"))
        continue;
      auto path = W::Child(base, dir.path().filename().u8string());
      auto group = W::Package(path);
      W::Check(packs.insert(W::Lower(group.front().pack)).second, "duplicate pack");
      next.insert(next.end(), group.begin(), group.end());
    }
  auto legacy = folder / L"ui_textures";
  if (fs::is_directory(legacy))
    for (auto& file : fs::directory_iterator(legacy)) {
      if (!file.is_regular_file() || W::Lower(file.path().extension().u8string()) != ".png") continue;
      Rule r;
      r.legacy = true;
      r.master = true;
      r.name = file.path().stem().u8string();
      r.key = "legacy/" + r.name;
      r.items = {"1"};
      r.files = {file.path()};
      r.priority = INT_MIN;
      next.push_back(r);
    }
  rules.swap(next);
  ForgetTargets();
  staging.clear();
  failedGroups.clear();
  errors.clear();
  ++revision;
  for (auto it = players.begin(); it != players.end();) {
    if (std::none_of(rules.begin(), rules.end(), [&](auto& r) { return r.key == it->first; }))
      it = players.erase(it);
    else {
      it->second.invalid.clear();
      ++it;
    }
  }
}
inline std::string Coords(Rect r, bool rounded) {
  char text[160];
  sprintf_s(text, rounded ? "%.0f,%.0f,%.0f,%.0f" : "%.8g,%.8g,%.8g,%.8g", r.x, r.y, r.w, r.h);
  return text;
}
inline void DescribePath(const Api& api, void* transform, Target& t) {
  for (int i = 0; transform && i < 128; ++i) {
    t.page = U::Name(transform);
    t.path = t.page + (t.path.empty() ? "" : "/" + t.path);
    transform = U::Call(api.parent, transform);
  }
}
inline std::vector<Target> Scan(const Api& api, bool discover = true) {
  std::vector<Target> out;
  std::set<std::string> names, controls;
  for (auto& r : rules) {
    names.insert(r.name);
    if (r.control) {
      const auto& path = r.spec.at("control");
      controls.insert(path.substr(path.rfind('/') + 1));
    }
  }
  Point cursor{};
  Visibility visibility(api);
  filtered = 0;
  bool seeking = picking && !locked && Visibility::CanProject(api);
  discover |= seeking;
  if (discover)
    ++discoveries;
  else
    ++revisits;
  if (seeking) {
    std::lock_guard<std::mutex> lock(panelLock);
    cursor = {mouse.x * visibility.width, mouse.y * visibility.height};
  }
  std::vector<Target> hovered;
  for (bool raw : {false, true}) {
    if (!seeking && std::none_of(rules.begin(), rules.end(), [&](auto& rule) { return rule.raw == raw; }))
      continue;
    void* args[] = {(raw ? api.rawType : api.imageType).Get()};
    Ref array;
    std::vector<void*> controlsToCheck;
    if (discover) {
      array = Ref::Make(U::Call(api.all, nullptr, args), false);
      controlsToCheck = U::ReferenceArray(array.Get());
    } else {
      for (auto& ref : tracked[raw]) controlsToCheck.push_back(ref.Get());
    }
    for (auto image : controlsToCheck) {
      if (!U::Alive(image) || !U::Scalar<bool>(api.visible, image)) continue;
      auto own = bindings.find(image);
      auto original = raw && own != bindings.end() ? own->second.original.Get()
                                                   : U::Call(raw ? api.rawTexture : api.sprite, image);
      if (!U::Alive(original)) continue;
      if (!raw && own == bindings.end() && U::Call(api.activeSprite, image) != original) continue;
      const bool dynamic = raw && il2cpp_object_get_class(original) != api.texture;
      const bool watched = !controls.empty() && controls.count(U::Name(image));
      if (dynamic && !seeking && !watched) continue;
      auto name = U::Name(original);
      if (dynamic && name.empty()) name = "Dynamic RawImage";
      if (!watched && (name.empty() || (!seeking && !names.count(name)))) continue;
      auto transform = U::Call(api.transform, image);
      Target t{};
      ScreenQuad quad;
      bool projected = false;
      if (!transform || !visibility.Check(image, transform, quad, t.depth, projected)) {
        ++filtered;
        continue;
      }
      bool hit = seeking && projected && quad.Contains(cursor);
      if (!hit && !watched && !names.count(name)) continue;
      t.image = Ref::Make(image, false);
      t.original = Ref::Make(original, false);
      t.name = name;
      t.raw = raw;
      t.dynamic = dynamic;
      auto texture = raw ? original : U::Call(api.textureOf, original);
      if (!U::Alive(texture)) continue;
      t.texture = U::Name(texture);
      t.textureWidth = U::Scalar<int>(api.width, texture);
      t.textureHeight = U::Scalar<int>(api.height, texture);
      if (raw) {
        t.w = t.textureWidth;
        t.h = t.textureHeight;
        auto uv = U::Scalar<Rect>(api.uv, image);
        t.uvValues = {uv.x, uv.y, uv.w, uv.h};
        t.uv = Coords(uv, false);
      } else {
        auto rect = U::Scalar<Rect>(api.rect, original);
        t.rect = Coords(rect, true);
        t.w = int(rect.w);
        t.h = int(rect.h);
        if (t.w <= 0 || t.h <= 0) continue;
        auto edges = U::Scalar<Rect>(api.border, original);
        auto center = U::Scalar<Point>(api.pivot, original);
        t.edges = {edges.x, edges.y, edges.w, edges.h};
        t.pivot = {center.x / rect.w, center.y / rect.h};
        t.ppu[0] = U::Scalar<float>(api.ppu, original);
      }
      DescribePath(api, transform, t);
      if (hit) {
        memcpy(t.box, quad.bounds, sizeof(t.box));
        hovered.push_back(t);
      }
      if (watched || (!dynamic && names.count(name))) out.push_back(std::move(t));
    }
  }
  ForgetTargets();
  for (auto& t : out) tracked[t.raw].push_back(t.image);
  visibilityLimited = visibility.limited;
  if (seeking) {
    std::stable_sort(hovered.begin(), hovered.end(), [](auto& a, auto& b) {
      return a.depth != b.depth ? a.depth > b.depth : a.path.size() > b.path.size();
    });
    const float dx = cursor.x - hoverAnchor.x, dy = cursor.y - hoverAnchor.y;
    if (hoverAnchor.x < 0.f || dx * dx + dy * dy > 144.f) {
      hoverAnchor = cursor;
      hoverOffset = 0;
    }
    candidates = std::move(hovered);
    if (candidates.empty()) {
      candidate = 0;
      hoverOffset = 0;
    } else {
      const int n = int(candidates.size());
      hoverOffset = ((hoverOffset % n) + n) % n;
      candidate = size_t(hoverOffset);
    }
    std::lock_guard<std::mutex> lock(panelLock);
    if (candidates.empty()) {
      hover.clear();
    } else {
      const auto& t = candidates[candidate];
      // Structured hover payload: line 1 = name, line 2 = meta, line 3 = path
      hover = "[" + std::to_string(candidate + 1) + "/" + std::to_string(candidates.size()) + "] " + t.name +
              "\n" + std::to_string(t.w) + " x " + std::to_string(t.h) + (t.raw ? " · RawImage" : " · Sprite") +
              (t.dynamic ? " · DYNAMIC" : "") + (t.texture.empty() ? "" : " · " + t.texture) + "\n" + t.path;
      memcpy(bounds, t.box, sizeof(bounds));
    }
  }
  return out;
}
inline bool Matches(Rule& r, const Target& t) {
  if (t.dynamic || r.name != t.name || r.raw != t.raw) return false;
  if (r.legacy) return true;
  if (r.w != t.w || r.h != t.h) return false;
  if (r.control && (r.spec["page"] != t.page || r.spec["control"] != t.path)) return false;
  return (r.spec["texture"].empty() || r.spec["texture"] == t.texture) &&
         (r.spec["texturewidth"].empty() || r.spec["texturewidth"] == std::to_string(t.textureWidth)) &&
         (r.spec["textureheight"].empty() || r.spec["textureheight"] == std::to_string(t.textureHeight)) &&
         (r.spec["rect"].empty() || r.spec["rect"] == t.rect) && W::SameGeometry(r.uv, t.uvValues) &&
         W::SameGeometry(r.border, t.edges) && W::SameGeometry(r.pivot, t.pivot) &&
         W::SameGeometry(r.ppu, t.ppu);
}
inline void Clear(const Api& api) {
  ForgetTargets();
  for (auto& kv : bindings) kv.second.Clear(api);
  bindings.clear();
  staging.clear();
  observations.clear();
  prefetch.wanted.clear();
  prefetch.speculative.clear();
  prefetch.Prune(++revision);
  for (auto& [key, player] : players) player.loading = player.visible = false;
}
inline void Update(const Api& api, const fs::path& state, int action, bool reapply, bool discover = true,
                   ULONGLONG now = GetTickCount64()) {
  for (auto it = bindings.begin(); it != bindings.end();) {
    auto& b = it->second;
    if (!b.Owns(api) || (!b.raw && U::Call(api.sprite, it->first) != b.original.Get())) {
      b.Clear(api);
      it = bindings.erase(it);
    } else
      ++it;
  }
  if (action == 8) {
    pickMessage.clear();
    pickMessageCode.clear();
    picking = Visibility::CanProject(api);
    if (!picking) {
      pickMessage = "Screen projection unavailable";
      pickMessageCode = "no_proj";
    }
    pickingRequested = picking;
    locked = false;
    candidates.clear();
    candidate = 0;
    hoverOffset = 0;
    hoverAnchor = {-1.f, -1.f};
  }
  if (action == 9 && !candidates.empty()) candidate = (candidate + 1) % candidates.size();
  if (action == 14 && !candidates.empty()) candidate = (candidate + candidates.size() - 1) % candidates.size();
  if (action == 15) ++hoverOffset;
  if (action == 16) --hoverOffset;
  {
    int reqCand = -1;
    std::string reqTgt;
    {
      std::lock_guard<std::mutex> lock(panelLock);
      reqCand = requestedCandidate;
      requestedCandidate = -1;
      reqTgt.swap(requestedTarget);
    }
    if (reqCand >= 0 && size_t(reqCand) < candidates.size()) candidate = size_t(reqCand);
    if (!reqTgt.empty()) selected = reqTgt;
  }
  if (action == 12) {
    locked = true;
    pickingRequested = false;
  }

  if (action == 11) {
    locked = false;
    pickingRequested = false;
    picking = false;
    candidates.clear();
    candidate = 0;
    hoverOffset = 0;
    hoverAnchor = {-1.f, -1.f};
  }
  if (locked && picking) {
    auto selectedImage = candidate < candidates.size() ? candidates[candidate].image.Get() : nullptr;
    Visibility visibility(api);
    candidates.erase(
        std::remove_if(candidates.begin(), candidates.end(),
                       [&](auto& t) {
                         auto image = t.image.Get();
                         if (!U::Alive(image) || !U::Scalar<bool>(api.visible, image) ||
                             !U::Alive(t.original.Get()))
                           return true;
                         ScreenQuad quad;
                         bool projected = false;
                         auto transform = U::Call(api.transform, image);
                         if (!transform || !visibility.Check(image, transform, quad, t.depth, projected))
                           return true;
                         Target location{};
                         DescribePath(api, transform, location);
                         if (location.path != t.path || location.page != t.page) return true;
                         if (t.raw && Coords(U::Scalar<Rect>(api.uv, image), false) != t.uv) return true;
                         auto current = t.raw && bindings.count(image)
                                            ? bindings.at(image).original.Get()
                                            : U::Call(t.raw ? api.rawTexture : api.sprite, image);
                         return current != t.original.Get();
                       }),
        candidates.end());
    auto match = std::find_if(candidates.begin(), candidates.end(),
                              [&](auto& t) { return t.image.Get() == selectedImage; });
    if (match == candidates.end()) {
      candidates.clear();
      picking = locked = false;
      pickMessage = "Selected control changed or disappeared. Pick again.";
      pickMessageCode = "lost";
    } else {
      candidate = size_t(match - candidates.begin());
    }
  }
  if ((action == 10 || action == 13) && locked) {
    Pick(state, action == 13);
    pickingRequested = false;
  }
  auto targets = Scan(api, discover);
  observations.clear();
  std::map<std::string, Rule*> masters;
  std::map<Rule*, int> count;
  for (auto& r : rules) {
    if (r.master) masters[r.key] = &r;
    auto& seen = observations[r.Identity()];
    for (auto& t : targets) {
      if (Matches(r, t)) {
        ++seen.matches;
        if (seen.paths.size() < 8) seen.paths.insert(t.path);
      } else if (r.control && r.raw == t.raw && r.spec["page"] == t.page && r.spec["control"] == t.path) {
        seen.changed = true;
      }
    }
    seen.changed = seen.changed && !seen.matches;
    if (r.control) {
      count[&r] = seen.matches;
      seen.ambiguous = seen.matches > 1;
    }
  }
  auto choice = masters.find(selected);
  if (choice == masters.end()) choice = masters.begin();
  if (action == 7 && choice != masters.end() && ++choice == masters.end()) choice = masters.begin();
  selected = choice == masters.end() ? "" : choice->first;
  using Hit = std::pair<Rule*, Target*>;
  std::map<std::string, std::vector<Hit>> hits;
  conflicts = 0;
  std::vector<Rule*> contenders;
  for (auto& t : targets) {
    contenders.clear();
    Rule* winner = nullptr;
    bool tie = false;
    for (auto& r : rules)
      if (!failedGroups.count(r.key) && Matches(r, t)) {
        contenders.push_back(&r);
        if (count[&r] > 1) {
          ++conflicts;
          continue;
        }
        if (!winner || r.Rank() > winner->Rank()) {
          winner = &r;
          tie = false;
        } else if (r.Rank() == winner->Rank())
          tie = true;
      }
    for (auto* r : contenders)
      if (tie || r != winner) ++observations[r->Identity()].blocked;
    if (tie) {
      ++conflicts;
      continue;
    }
    if (winner) hits[winner->key].emplace_back(winner, &t);
  }
  std::set<void*> keep;
  std::map<void*, Binding> pendingImages;
  decode = {};
  using CacheKey = std::tuple<std::string, void*, bool>;
  std::map<CacheKey, std::shared_ptr<Picture>> cache;
  for (auto list : {&bindings, &staging})
    for (auto& [image, b] : *list) cache[{b.stamp, b.original.Get(), b.raw}] = b.picture;
  static ULONGLONG lastSave = 0;
  bool save = action || now - lastSave > 2000;
  if (save) lastSave = now;
  std::ostringstream panel;
  std::ostringstream stateRows;
  for (auto& [key, master] : masters) {
    auto& r = *master;
    auto file = state / L"progress" / fs::u8path(key + ".txt");
    auto [it, fresh] = players.try_emplace(key);
    auto& player = it->second;
    if (fresh && !r.legacy) player.Load(file);
    const auto before = std::make_tuple(player.current, player.paused, player.restored);
    const bool orderChanged = player.previousOrder != r.items;
    if (reapply) player.restored = false;
    if (key == selected) {
      if (!player.restored && (action == 3 || action == 4)) {
        player.Step(r, action == 3);
        player.resuming = true;
      }
      if (action == 5) {
        player.paused = !player.paused;
        player.last = 0;
      }
      if (action == 6) player.restored = !player.restored;
    }
    auto& columns = hits[key];
    auto shown = std::any_of(columns.begin(), columns.end(), [](auto& h) { return h.first->master; });
    player.Tick(r, shown, now);
    player.loading = false;
    if (!player.restored && !columns.empty()) {
      std::map<void*, Binding> ready;
      bool valid = false;
      for (size_t tries = 0; tries < r.items.size(); ++tries) {
        ready.clear();
        auto row = player.Index(r);
        try {
          bool loading = false;
          for (auto [rule, target] : columns) {
            auto image = target->image.Get();
            auto original = target->original.Get();
            auto& path = rule->files.at(row);
            if (path.empty()) continue;
            auto stamp = std::to_string(revision) + ":" + path.u8string();
            if (errors.count(stamp)) throw std::runtime_error("invalid image");
            auto [slot, first] = cache.try_emplace(CacheKey{stamp, original, target->raw});
            auto& pic = slot->second;
            // A read completing midway through this scan must not split identical targets.
            if (!first && !pic) {
              loading = true;
              continue;
            }
            if (first) {
              try {
                const auto area = size_t(target->w) * target->h;
                if (!decode.Allows(area)) {
                  ++decode.deferred;
                  loading = true;
                  prefetch.wanted.insert(path);
                  continue;
                }
                auto input = prefetch.Take(path, revision);
                if (!input) {
                  loading = true;
                  continue;
                }
                decode.Begin(area);
                pic = std::make_shared<Picture>();
                pic->Load(api, *input, original, target->raw, target->w, target->h);
                Require(pic->w == target->w && pic->h == target->h, "size mismatch");
              } catch (const std::exception& ex) {
                errors.insert(stamp);
                Log("%s: %s", path.u8string().c_str(), ex.what());
                throw;
              }
            }
            ready[image] = {target->image, target->original, pic, target->raw, key, stamp, rule->Identity()};
          }
          if (loading) {
            player.loading = true;
            pendingImages.insert(ready.begin(), ready.end());
            for (auto [rule, target] : columns) {
              auto image = target->image.Get();
              auto old = bindings.find(image);
              if (old != bindings.end() && old->second.key == key &&
                  old->second.original.Get() == target->original.Get())
                keep.insert(image);
            }
            break;
          }
          valid = true;
          break;
        } catch (const std::exception&) {
          if (!player.Reject(r)) break;
        }
      }
      if (!valid && !player.loading) failedGroups.insert(key);
      if (valid && r.items.size() > player.invalid.size() + 1 && !player.paused) {
        const size_t next = player.Peek(r);
        if (next < r.items.size())
          for (auto& hit : columns) prefetch.Next(hit.first->files[next]);
      }
      if (valid)
        for (auto& [image, b] : ready) {
          keep.insert(image);
          if (!b.Owns(api)) {
            void* arg[] = {(b.raw ? b.picture->texture : b.picture->sprite).Get()};
            U::Call(b.raw ? api.setTexture : api.setOverride, image, arg);
          }
          bindings[image] = b;
        }
    }
    if (!player.loading && !failedGroups.count(key)) {
      for (auto [rule, target] : columns)
        if (player.restored || rule->files.at(player.Index(r)).empty())
          ++observations[rule->Identity()].skipped;
    }
    const bool progressChanged =
        before != std::tie(player.current, player.paused, player.restored) || orderChanged;
    player.progressDirty |= progressChanged;
    if (!r.legacy &&
        (progressChanged || (save && (player.progressDirty || player.savedElapsed != player.elapsed))))
      player.Save(file);
    if (key == selected)
      panel << key << "  " << r.name << "  " << r.mode << "  " << player.Index(r) + 1 << "/" << r.items.size()
            << "  valid: " << r.items.size() - player.invalid.size() << (player.loading ? "  loading" : "")
            << (player.paused ? "  paused" : "") << (player.restored ? "  original" : "") << "\n"
            << (r.files[player.Index(r)].empty() ? "@original"
                                                 : r.files[player.Index(r)].filename().u8string());
    const size_t curIdx = player.Index(r);
    const std::string curFile =
        curIdx < r.files.size() ? (r.files[curIdx].empty() ? "@original" : r.files[curIdx].filename().u8string())
                                : "";
    stateRows << "M\t" << SanitizeField(key) << '\t' << SanitizeField(r.pack) << '\t' << SanitizeField(r.name)
              << '\t' << SanitizeField(r.mode) << '\t' << (curIdx < r.items.size() ? curIdx + 1 : 0) << '\t'
              << r.items.size() << '\t' << (r.items.size() - player.invalid.size()) << '\t'
              << (player.loading ? 1 : 0) << '\t' << (player.paused ? 1 : 0) << '\t' << (player.restored ? 1 : 0)
              << '\t' << SanitizeField(curFile) << '\t' << columns.size() << '\n';
  }
  for (auto it = bindings.begin(); it != bindings.end();) {
    if (keep.count(it->first)) {
      ++it;
      continue;
    }
    it->second.Clear(api);
    it = bindings.erase(it);
  }
  peakDecodes = std::max(peakDecodes, decode.count);
  totalDeferred += decode.deferred;
  staging.swap(pendingImages);
  prefetch.Prune(revision);
  panel << "\nConflicts: " << conflicts << "  Errors: " << errors.size();
  if (visibilityLimited) panel << "\nVisibility checks limited";
  if (!errors.empty()) panel << "\n" << *errors.begin();
  if (picking) {
    panel << "\nPick " << candidates.size() << "  ";
    if (candidate < candidates.size()) panel << Describe(candidates[candidate]);
  }
  std::ostringstream v2;
  v2 << "S\t" << bindings.size() << '\t' << rules.size() << '\t' << masters.size() << '\t' << conflicts << '\t'
     << errors.size() << '\t' << (visibilityLimited ? 1 : 0) << '\t' << (picking ? 1 : 0) << '\t'
     << (locked ? 1 : 0) << '\t' << (candidate < candidates.size() ? int(candidate) : -1) << '\t'
     << candidates.size() << '\t' << (errors.empty() ? "" : SanitizeField(*errors.begin())) << '\t'
     << SanitizeField(pickMessageCode) << '\t' << SanitizeField(selected) << '\n';
  v2 << stateRows.str();
  if (picking && locked) {
    for (size_t ci = 0; ci < candidates.size() && ci < 24; ++ci) {
      const auto& c = candidates[ci];
      v2 << "C\t" << ci << '\t' << SanitizeField(c.name) << '\t' << c.w << '\t' << c.h << '\t'
         << (c.raw ? 1 : 0) << '\t' << (c.dynamic ? 1 : 0) << '\t' << SanitizeField(c.page) << '\t'
         << SanitizeField(c.path) << '\t' << SanitizeField(c.texture) << '\n';
    }
  }
  std::lock_guard<std::mutex> lock(panelLock);
  selectedName = locked && picking && candidate < candidates.size() ? candidates[candidate].name : "";
  if (!pickMessage.empty()) panel << "\n" << pickMessage;
  panelText = panel.str();
  panelState = v2.str();
}
struct RefreshReport {
  int hits = 0, blocked = 0, skipped = 0, waiting = 0;
  size_t failures = 0;
  std::string result;
};
inline RefreshReport CheckRefresh(const std::string& id, const std::string& version, bool disable) {
  RefreshReport report;
  bool found = false, present = false, loading = false, failed = false;
  for (const auto& r : rules) {
    if (r.pack != id) continue;
    present = true;
    if (r.revision != version) continue;
    found = true;
    const auto seen = observations.find(r.Identity());
    if (seen != observations.end()) {
      const auto& obs = seen->second;
      report.blocked += obs.blocked;
      report.skipped += obs.skipped + int(obs.changed);
      if (!obs.matches && !obs.changed) ++report.waiting;
    }
    if (!r.master) continue;
    const auto it = players.find(r.key);
    if (it == players.end()) continue;
    loading |= it->second.loading;
    failed |= failedGroups.count(r.key) != 0;
    report.failures += it->second.invalid.size();
  }
  for (const auto& [image, b] : bindings) {
    if (b.identity.rfind(id + "/", 0) != 0) continue;
    present = true;
    if (b.identity.rfind(id + "/" + version + "/", 0) == 0 &&
        b.stamp.rfind(std::to_string(revision) + ":", 0) == 0)
      ++report.hits;
  }
  report.result = disable   ? (present ? "stale" : "disabled")
                  : !found  ? "stale"
                  : loading ? "loading"
                  : report.hits
                      ? (failed || report.blocked || report.skipped || report.waiting ? "partial" : "applied")
                  : failed         ? "failed"
                  : report.blocked ? "conflict"
                  : report.skipped ? "skipped"
                                   : "waiting";
  return report;
}

inline std::string Diagnostics(const std::string& instance) {
  size_t bytes = 0;
  std::map<std::string, int> hits;
  std::set<Picture*> pictures;
  for (auto& [image, b] : bindings) {
    ++hits[b.identity];
    if (pictures.insert(b.picture.get()).second) bytes += size_t(b.picture->w) * b.picture->h * 4;
  }
  for (auto& [image, b] : staging)
    if (pictures.insert(b.picture.get()).second) bytes += size_t(b.picture->w) * b.picture->h * 4;
  std::ostringstream out;
  out << "{\"instance\":" << Json(instance) << ",\"hits\":" << bindings.size() << ",\"filtered\":" << filtered
      << ",\"visibilityLimited\":" << (visibilityLimited ? "true" : "false")
      << ",\"discoveries\":" << discoveries << ",\"revisits\":" << revisits << ",\"decodes\":" << decode.count
      << ",\"peakDecodes\":" << peakDecodes << ",\"totalDeferred\":" << totalDeferred
      << ",\"pictures\":" << pictures.size() << ",\"queue\":" << prefetch.queue.size()
      << ",\"bytes\":" << bytes << ",\"durationMs\":" << lastUpdate << ",\"failed\":" << errors.size()
      << ",\"conflicts\":" << conflicts << ",\"active\":{";
  bool first = true;
  for (auto& [key, count] : hits) {
    if (!first) out << ',';
    first = false;
    out << Json(key) << ':' << count;
  }
  out << "},\"observed\":{";
  first = true;
  for (const auto& [key, seen] : observations) {
    if (!seen.matches && !seen.changed) continue;
    if (!first) out << ',';
    first = false;
    out << Json(key) << ":{\"matches\":" << seen.matches
        << ",\"changed\":" << (seen.changed ? "true" : "false")
        << ",\"ambiguous\":" << (seen.ambiguous ? "true" : "false") << ",\"paths\":[";
    bool comma = false;
    for (auto& path : seen.paths) {
      if (comma) out << ',';
      out << Json(path);
      comma = true;
    }
    out << "]}";
  }
  out << "}}";
  return out.str();
}
}  // namespace Entry::UiTextures
