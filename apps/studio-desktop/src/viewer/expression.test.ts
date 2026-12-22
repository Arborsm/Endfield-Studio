import { describe, it, expect } from 'vitest';
import { evaluateExpression, evaluateVisibility, ExpressionError } from './expression';

const vars = { switch: 0, switch_17: 1, volume: 2.5, flag: 1 };

describe('EFF expression evaluator', () => {
  it('evaluates literals and variables', () => {
    expect(evaluateExpression('1', vars)).toBe(1);
    expect(evaluateExpression('2.5', vars)).toBe(2.5);
    expect(evaluateExpression('true', vars)).toBe(1);
    expect(evaluateExpression('false', vars)).toBe(0);
    expect(evaluateExpression('$switch_17', vars)).toBe(1);
  });

  it('respects operator precedence', () => {
    expect(evaluateExpression('1 + 2 * 3', vars)).toBe(7);
    expect(evaluateExpression('(1 + 2) * 3', vars)).toBe(9);
    expect(evaluateExpression('1 + 2 > 2 && 3 > 2', vars)).toBe(1);
    expect(evaluateExpression('1 || 0 && 0', vars)).toBe(1); // && binds tighter than ||
    expect(evaluateExpression('10 % 3 + 1', vars)).toBe(2);
  });

  it('evaluates comparisons and equality as numbers', () => {
    expect(evaluateExpression('$switch_17 == 1', vars)).toBe(1);
    expect(evaluateExpression('$switch == 1', vars)).toBe(0);
    expect(evaluateExpression('$switch != 1', vars)).toBe(1);
    expect(evaluateExpression('2 >= 2', vars)).toBe(1);
    expect(evaluateExpression('2 < 1', vars)).toBe(0);
  });

  it('handles unary operators', () => {
    expect(evaluateExpression('!$switch', vars)).toBe(1);
    expect(evaluateExpression('!$switch_17', vars)).toBe(0);
    expect(evaluateExpression('-$volume', vars)).toBe(-2.5);
    expect(evaluateExpression('!!$switch_17', vars)).toBe(1);
  });

  it('short-circuits logical operators', () => {
    // right side would throw on undeclared variable if evaluated eagerly…
    // but short-circuiting still parses it, so use division by zero instead
    expect(evaluateExpression('0 && 1', vars)).toBe(0);
    expect(evaluateExpression('1 || 0', vars)).toBe(1);
  });

  it('throws on division by zero', () => {
    expect(() => evaluateExpression('1 / 0', vars)).toThrow(ExpressionError);
    expect(() => evaluateExpression('1 % 0', vars)).toThrow(ExpressionError);
  });

  it('throws on undeclared variables', () => {
    expect(() => evaluateExpression('$nope == 1', vars)).toThrow(ExpressionError);
  });

  it('throws on malformed input', () => {
    expect(() => evaluateExpression('(1 + 2', vars)).toThrow(ExpressionError);
    expect(() => evaluateExpression('1 2', vars)).toThrow(ExpressionError);
    expect(() => evaluateExpression('', vars)).toThrow(ExpressionError);
  });

  it('evaluates real package visibility expressions', () => {
    expect(evaluateVisibility('($switch_17 == 1)', vars)).toBe(true);
    expect(evaluateVisibility('($switch_17 == 0)', vars)).toBe(false);
    expect(evaluateVisibility('', vars)).toBe(true); // empty = always visible
    expect(evaluateVisibility('$switch == 0 && $switch_17 == 1', vars)).toBe(true);
  });

  it('evaluates built-in math functions used by M23 rules', () => {
    expect(evaluateExpression('clamp(0.4 / 0.8, 0, 1)', vars)).toBeCloseTo(0.5);
    expect(evaluateExpression('clamp(-2, 0, 1)', vars)).toBe(0);
    expect(evaluateExpression('clamp(1.2 / 0.8, 0, 1)', vars)).toBe(1);
    expect(evaluateExpression('abs(-$volume)', vars)).toBe(2.5);
    expect(evaluateExpression('abs($volume)', vars)).toBe(2.5);
    expect(evaluateExpression('sqrt(9)', vars)).toBe(3);
    expect(evaluateExpression('sqrt(0)', vars)).toBe(0);
    expect(evaluateExpression('min($volume, 1.5)', vars)).toBe(1.5);
    expect(evaluateExpression('max(0, -$volume)', vars)).toBe(0);
    expect(evaluateExpression('max(0, $volume)', vars)).toBe(2.5);
    expect(evaluateExpression('lerp(10, 20, 0.25)', vars)).toBeCloseTo(12.5);
    expect(evaluateExpression('lerp(0.2, 0.8, clamp($volume - 2, 0, 1))', vars)).toBeCloseTo(0.5);
  });

  it('evaluates ternary expressions including right-associative nesting and short-circuiting', () => {
    expect(evaluateExpression('($switch == 0) ? (50) : (0)', vars)).toBe(50);
    expect(evaluateExpression('($switch_17 == 0) ? (50) : (0)', vars)).toBe(0);
    expect(
      evaluateExpression('($switch == 1) ? (10) : ($switch_17 == 1) ? (25) : (50)', vars),
    ).toBe(25);
    // Untaken branch does not trigger division by zero or sqrt(-1).
    expect(evaluateExpression('$switch != 0 ? 1 / $switch : 42', vars)).toBe(42);
    expect(evaluateExpression('$switch == 0 ? 7 : sqrt(-1)', vars)).toBe(7);
    expect(evaluateExpression('0 && (1 / 0)', vars)).toBe(0);
    expect(evaluateExpression('1 || (1 / 0)', vars)).toBe(1);
  });

  it('rejects invalid function calls, negative sqrt, and malformed ternaries', () => {
    expect(() => evaluateExpression('sqrt(-1)', vars)).toThrow(ExpressionError);
    expect(() => evaluateExpression('unknown(1)', vars)).toThrow(ExpressionError);
    expect(() => evaluateExpression('clamp(1, 2)', vars)).toThrow(ExpressionError);
    expect(() => evaluateExpression('abs()', vars)).toThrow(ExpressionError);
    expect(() => evaluateExpression('min(1, 2, 3)', vars)).toThrow(ExpressionError);
    expect(() => evaluateExpression('clamp + 1', vars)).toThrow(ExpressionError);
    expect(() => evaluateExpression('$switch ? 1', vars)).toThrow(ExpressionError);
  });
});
