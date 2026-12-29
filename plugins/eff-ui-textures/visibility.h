#pragma once
#include <cmath>

namespace Entry::UiTextures {
struct Position {
  float x, y, z;
};
struct ScreenQuad {
  Point points[4]{};
  float bounds[4]{};
  bool Intersects(float width, float height) {
    if (!(width > 0 && height > 0)) return false;
    float left = width, bottom = height, right = 0, top = 0;
    for (auto p : points) {
      if (!std::isfinite(p.x) || !std::isfinite(p.y)) return false;
      left = std::min(left, p.x);
      bottom = std::min(bottom, p.y);
      right = std::max(right, p.x);
      top = std::max(top, p.y);
    }
    if (left >= right || bottom >= top) return false;
    // Test the quad's edge normals as well as screen X/Y. A rotated rect
    // outside a corner can have a bounding box that overlaps the screen.
    float area = 0;
    for (int i = 0; i < 4; ++i) {
      auto a = points[i], b = points[(i + 1) % 4];
      area += a.x * b.y - b.x * a.y;
      float nx = a.y - b.y, ny = b.x - a.x;
      float low = nx * a.x + ny * a.y, high = low;
      for (auto p : points) {
        low = std::min(low, nx * p.x + ny * p.y);
        high = std::max(high, nx * p.x + ny * p.y);
      }
      if (low >= std::max(0.f, nx * width) + std::max(0.f, ny * height) ||
          high <= std::min(0.f, nx * width) + std::min(0.f, ny * height))
        return false;
    }
    bounds[0] = std::max(0.f, left / width);
    bounds[1] = std::max(0.f, bottom / height);
    bounds[2] = std::min(1.f, right / width);
    bounds[3] = std::min(1.f, top / height);
    return std::isfinite(area) && std::abs(area) > 0.001f;
  }
  bool Contains(Point point) const {
    bool positive = false, negative = false;
    for (int i = 0; i < 4; ++i) {
      auto a = points[i], b = points[(i + 1) % 4];
      auto cross = (point.x - a.x) * (b.y - a.y) - (point.y - a.y) * (b.x - a.x);
      positive |= cross > 0;
      negative |= cross < 0;
    }
    return !(positive && negative);
  }
};

struct Visibility {
  const Api& api;
  Ref corners;
  float width = 0, height = 0;
  bool limited = false;
  static bool CanProject(const Api& a) { return a.corners && a.canvas && a.renderMode; }
  explicit Visibility(const Api& a) : api(a) {
    limited = !CanProject(a) || !a.renderer || !a.culled || !a.inheritedAlpha || !a.color || !a.alpha;
    if (CanProject(a)) {
      width = float(U::Scalar<int>(a.screenW));
      height = float(U::Scalar<int>(a.screenH));
    }
  }
  bool Check(void* image, void* transform, ScreenQuad& quad, int& depth, bool& projected) {
    projected = false;
    if (api.color && !(U::Scalar<Rect>(api.color, image).h > 0)) return false;
    if (api.renderer) {
      auto renderer = U::Call(api.renderer, image);
      if (!U::Alive(renderer) || (api.culled && U::Scalar<bool>(api.culled, renderer)) ||
          (api.alpha && !(U::Scalar<float>(api.alpha, renderer) > 0)) ||
          (api.inheritedAlpha && !(U::Scalar<float>(api.inheritedAlpha, renderer) > 0)))
        return false;
      if (api.depth) depth = U::Scalar<int>(api.depth, renderer);
    }
    if (!CanProject(api)) return true;
    auto canvas = U::Call(api.canvas, image);
    if (!U::Alive(canvas) || !U::Scalar<bool>(api.visible, canvas)) return false;
    if (api.rootCanvas) canvas = U::Call(api.rootCanvas, canvas);
    if (!U::Alive(canvas) || !U::Scalar<bool>(api.visible, canvas)) return false;
    int mode = U::Scalar<int>(api.renderMode, canvas);
    void* camera = nullptr;
    if (mode != 0) {
      if (!api.worldCamera) {
        limited = true;
        return false;
      }
      camera = U::Call(api.worldCamera, canvas);
      if (!U::Alive(camera)) {
        // Screen Space - Camera with no camera assigned behaves as overlay.
        if (mode != 1) {
          limited = true;
          return false;
        }
        camera = nullptr;
      } else if (!api.project || !U::Scalar<bool>(api.visible, camera)) {
        if (!api.project) limited = true;
        return false;
      }
    }
    if (!corners.Get()) corners = Ref::Make(il2cpp_array_new(api.vec3, 4), false);
    Require(corners.Get(), "corner allocation failed");
    void* args[] = {corners.Get()};
    U::Call(api.corners, transform, args);
    Position world[4];
    static_assert(sizeof(Position) == 12);
    memcpy(world, static_cast<char*>(corners.Get()) + 32, sizeof(world));
    for (int i = 0; i < 4; ++i) {
      auto p = world[i];
      if (camera) {
        void* input[] = {&world[i]};
        p = U::Scalar<Position>(api.project, camera, input);
        if (!(p.z > 0)) return false;
      }
      quad.points[i] = {p.x, p.y};
    }
    projected = true;
    return quad.Intersects(width, height);
  }
};
}  // namespace Entry::UiTextures
