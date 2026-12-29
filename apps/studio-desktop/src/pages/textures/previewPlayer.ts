/** Local rehearsal only. A row enters history after every column has loaded. */
export class PreviewPlayer {
  private bag: number[] = [];
  private back: number[] = [];
  private forward: number[] = [];
  readonly failures = new Map<number, string>();
  current = -1;

  constructor(
    readonly count: number,
    readonly shuffle: boolean,
  ) {}

  get canGoBack() {
    return this.back.length > 0 || (!this.shuffle && this.count - this.failures.size > 1);
  }

  private draw(previous: boolean, from: number) {
    const history = previous ? this.back : this.forward;
    while (history.length) {
      const candidate = history.pop()!;
      if (!this.failures.has(candidate)) return candidate;
    }
    if (this.shuffle) {
      if (previous) return -1;
      while (this.bag.length && this.failures.has(this.bag[this.bag.length - 1])) this.bag.pop();
      if (!this.bag.length) {
        const values = Array.from({ length: this.count }, (_, i) => i).filter(
          (i) => !this.failures.has(i),
        );
        for (let i = values.length - 1; i > 0; i--) {
          const j = Math.floor(Math.random() * (i + 1));
          [values[i], values[j]] = [values[j], values[i]];
        }
        const last = values.length - 1;
        if (last > 0 && values[last] === this.current)
          [values[last], values[0]] = [values[0], values[last]];
        this.bag = values;
      }
      return this.bag.pop() ?? -1;
    }
    for (let step = 1; step <= this.count; step++) {
      const candidate = (from + (previous ? -step : step) + this.count) % this.count;
      if (!this.failures.has(candidate)) return candidate;
    }
    return -1;
  }

  async advance(load: (row: number) => Promise<void>, previous = false, first?: number) {
    let from = this.current;
    for (let i = 0; i < this.count; i++) {
      const candidate = i === 0 && first !== undefined ? first : this.draw(previous, from);
      if (candidate < 0) return this.current;
      try {
        await load(candidate);
      } catch (error) {
        this.failures.set(candidate, String(error));
        from = candidate;
        continue;
      }
      if (this.current >= 0 && candidate !== this.current && !this.failures.has(this.current)) {
        const history = previous ? this.forward : this.back;
        history.push(this.current);
        if (history.length > 256) history.shift();
      }
      this.current = candidate;
      return candidate;
    }
    return -1;
  }
}
