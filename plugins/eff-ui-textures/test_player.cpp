#define NOMINMAX
#include <windows.h>
#include <cassert>
#include "workshop.h"
namespace Entry {
inline void Require(bool ok, const char* why) { Workshop::Check(ok, why); }
}  // namespace Entry
#include "prefetch.h"
using namespace Workshop;
static void TestAsyncRead(const fs::path& root) {
  using namespace Entry::UiTextures;
  Prefetch reader;
  auto file = root / "prefetch.png";
  std::promise<Bytes> delayed;
  reader.queue.emplace(file, Prefetch::Pending{1, delayed.get_future()});
  assert(!reader.Take(file, 1));
  delayed.set_value(Bytes(40, 7));
  assert(!reader.Take(file, 2));
  std::ofstream(file, std::ios::binary) << std::string(40, 'x');
  reader.Prune(2);
  reader.queue.at(file).data.wait();
  assert(reader.Take(file, 2).value() == Bytes(40, 'x'));
  for (int i = 0; i < 100; ++i) reader.Next(root / std::to_string(i));
  reader.Prune(2);
  assert(reader.queue.size() == 2);
  for (auto& item : reader.queue) item.second.data.wait();
  reader.Prune(2);
  assert(reader.queue.empty());
  fs::remove(file);
  puts("PASS: pending reads, stale generation, prefetch cap and release");
}
static void TestVisibilityAndFailures() {
  Rule r;
  r.items = {"a", "b", "c", "d"};
  r.mode = "on_enter";
  Player p;
  p.Tick(r, false, 10);
  p.Tick(r, false, 20);
  p.Tick(r, true, 30);
  assert(p.current == "a");
  p.Tick(r, true, 40);
  assert(p.current == "a");
  p.Tick(r, false, 50);
  p.Tick(r, true, 60);
  assert(p.current == "b");
  assert(p.Reject(r) && p.current == "c");
  p.Step(r, true);
  assert(p.current == "a");
  p.Step(r);
  assert(p.current == "c");
  r.mode = "interval";
  r.seconds = 1;
  p.Tick(r, true, 100);
  p.loading = true;
  p.Tick(r, true, 10000);
  p.loading = false;
  p.Tick(r, true, 10500);
  assert(p.current == "c" && p.elapsed == 500);
  p.Step(r);
  p.Tick(r, true, 12000);
  assert(p.current == "d" && !p.elapsed);
  for (bool shuffle : {false, true}) {
    r.shuffle = shuffle;
    Player invalid;
    invalid.Tick(r, true, 1);
    std::set<std::string> attempted;
    do {
      assert(attempted.insert(invalid.current).second);
    } while (invalid.Reject(r));
    assert(attempted.size() == r.items.size());
    assert(invalid.back.empty() && !invalid.Step(r));
    invalid.invalid.erase("b");
    for (int i = 0; i < 100; ++i) assert(invalid.Step(r) && invalid.current == "b");
  }
  puts(
      "PASS: late master, stable scan, skipped rows, visible interval, single survivor and all-invalid stop");
}
int main() {
  auto root = fs::current_path() / ("contract-" + std::to_string(GetCurrentProcessId()));
  fs::create_directory(root);
  TestAsyncRead(root);
  TestVisibilityAndFailures();
  std::string header =
      "[Mod]\nformat=1\nid=menu\n[Texture.main]\nname=menu\ntype=Sprite\nscope=resource\nall=1\nwidth="
      "90\nheight=90\n";
  auto write = [&](const std::string& fields) { std::ofstream(root / "texture.ini") << header << fields; };
  write("frame.1=a.png\nframe.2=b.png\nitem.1=first\nitem.2=second\n");
  assert(Package(root).front().items.at(1) == "second");
  write("file=@original\nitem.1=original\n");
  assert(Package(root).front().files.at(0).empty());
  write("file=a.png\nrank=5\n");
  auto a = Package(root).front(), b = a;
  b.rank = 4;
  assert(a.Rank() > b.Rank());
  b.control = true;
  assert(a.Rank() < b.Rank());
  a.priority = 1;
  assert(a.Rank() > b.Rank());
  b = a;
  b.id = "banner";
  assert(b.Rank() == a.Rank() && b.Identity() != a.Identity());
  b = a;
  b.revision = "new";
  assert(b.Identity() != a.Identity());
  puts("PASS: priority, scope, explicit rank, tie and per-column revision identity");
  for (auto bad : {"file=../a.png", "file=a.png\nframe.1=b.png", "file=a.png\nborder=55,0,55,0",
                   "frame.2=a.png", "frame.1=@original\nframe.2=b.png", "file=a.png\ngroup=a"}) {
    write(bad);
    bool rejected = false;
    try {
      Package(root);
    } catch (const std::exception&) {
      rejected = true;
    }
    assert(rejected);
  }
  fs::remove(root / "texture.ini");
  fs::remove(root);
  puts("PASS: native manifest, unsafe paths, mixed fields, borders, gaps and groups");
  for (int n : {1, 2, 12, 100}) {
    Rule r;
    r.mode = "on_enter";
    for (int i = 0; i < n; ++i) r.items.push_back(std::to_string(i));
    Player p;
    p.Tick(r, true, 100);
    assert(p.current == "0");
    p.Tick(r, true, 200);
    assert(p.current == "0");
    p.Tick(r, false, 300);
    p.Tick(r, true, 400);
    assert(p.Index(r) == 1 % n);
    p.paused = true;
    p.Tick(r, false, 500);
    p.Tick(r, true, 600);
    assert(p.Index(r) == 1 % n);
    r.mode = "interval";
    r.seconds = 1;
    p.paused = false;
    p.Tick(r, true, 1100);
    p.Tick(r, false, 1200);
    p.Tick(r, true, 3000);
    assert(p.Index(r) == 1 % n);
    p.Tick(r, true, 3500);
    assert(p.Index(r) == 2 % n);
    r.mode = "manual";
    p.Tick(r, true, 8000);
    assert(p.Index(r) == 2 % n);
    r.shuffle = true;
    p = Player{};
    for (int round = 0; round < 20; ++round) {
      std::set<std::string> seen;
      for (int i = 0; i < n; ++i) {
        auto old = p.current;
        auto prefetched = p.Peek(r);
        assert(p.Peek(r) == prefetched && p.current == old);
        p.Step(r);
        assert(p.Index(r) == prefetched);
        assert(n == 1 || old != p.current);
        assert(seen.insert(p.current).second);
      }
    }
    auto last = p.current;
    p.Step(r, true);
    p.Step(r);
    assert(p.current == last);
    auto file = fs::current_path() / "resume-test.txt";
    p.Save(file);
    Player restored;
    restored.Load(file);
    fs::remove(file);
    r.mode = "on_enter";
    std::reverse(r.items.begin(), r.items.end());
    restored.Tick(r, true, 9000);
    assert(restored.current == last && restored.bag == p.bag && restored.back == p.back);
  }
  Rule edited;
  edited.mode = "on_enter";
  edited.items = {"a", "b", "c", "d"};
  Player before;
  before.Tick(edited, true, 1);
  before.Step(edited);
  auto progress = fs::current_path() / "resume-edited.txt";
  before.Save(progress);
  Player after;
  after.Load(progress);
  fs::remove(progress);
  edited.items = {"new", "a", "d"};
  after.Tick(edited, true, 2);
  assert(after.current == "d");
  edited.items = {"new", "a"};
  after.Tick(edited, true, 3);
  assert(after.current == "new");
  puts("PASS: playlist sizes 1/2/12/100; enter, interval, manual, shuffle, history, deletion and resume");
}
