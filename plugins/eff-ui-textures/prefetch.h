#pragma once
#include <future>
#include <fstream>
#include <set>
#include <optional>

namespace Entry::UiTextures {
// Workers own only byte vectors. Never send GC handles or Unity objects to them.
using Bytes = std::vector<unsigned char>;
namespace fs = std::filesystem;
inline Bytes ReadPng(const fs::path& path) {
  std::ifstream stream(path, std::ios::binary | std::ios::ate);
  auto size = static_cast<std::streamoff>(stream.tellg());
  Require(size >= 33 && size <= 32 * 1024 * 1024, "bad PNG size");
  Bytes data(static_cast<size_t>(size));
  stream.seekg(0);
  Require(bool(stream.read(reinterpret_cast<char*>(data.data()), size)), "PNG read failed");
  return data;
}
struct Prefetch {
  struct Pending {
    int generation;
    std::future<Bytes> data;
  };
  std::map<fs::path, Pending> queue;
  std::set<fs::path> wanted, speculative;
  void Next(const fs::path& path) {
    if (!path.empty() && speculative.size() < 2) speculative.insert(path);
  }
  void Start(const fs::path& path, int generation) {
    if (queue.size() >= 2 || queue.count(path)) return;
    queue.emplace(path, Pending{generation, std::async(std::launch::async, ReadPng, path)});
  }
  std::optional<Bytes> Take(const fs::path& path, int generation) {
    wanted.insert(path);
    Start(path, generation);
    auto found = queue.find(path);
    if (found == queue.end() || found->second.generation != generation ||
        found->second.data.wait_for(std::chrono::seconds(0)) != std::future_status::ready)
      return std::nullopt;
    auto task = std::move(found->second.data);
    queue.erase(found);
    wanted.erase(path);
    return task.get();
  }
  void Prune(int generation) {
    for (auto it = queue.begin(); it != queue.end();) {
      bool keep = wanted.count(it->first) || (wanted.empty() && speculative.count(it->first));
      if ((!keep || generation != it->second.generation) &&
          it->second.data.wait_for(std::chrono::seconds(0)) == std::future_status::ready)
        it = queue.erase(it);
      else
        ++it;
    }
    for (auto& path : wanted) Start(path, generation);
    for (auto& path : speculative) Start(path, generation);
    wanted.clear();
    speculative.clear();
  }
};
inline Prefetch prefetch;
}  // namespace Entry::UiTextures
