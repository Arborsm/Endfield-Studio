/**
 * EFF expression evaluator — TypeScript port of the semantics documented in
 * docs/studio-tauri-rewrite-plan.md appendix B (authority:
 * reference/upstream/EFF/src/eiem_expression.h).
 *
 * - Variables start with `$`; first char after `$` must be a letter or `_`,
 *   the rest may be alphanumeric/underscore. Every variable must be declared
 *   in the provided defaults — unknown variables are an error.
 * - Literals: floats, `true`, `false`.
 * - Built-in math functions: `clamp(x, lo, hi)`, `abs(x)`, `sqrt(x)`,
 *   `min(a, b)`, `max(a, b)`, `lerp(a, b, t)`.
 * - Unary `! - +`; binary `|| && == != <= >= < > + - * / %`;
 *   ternary `cond ? a : b` (right-associative).
 * - Precedence: ternary < `||` < `&&` < equality < comparison < additive <
 *   multiplicative < unary.
 * - `&&`/`||`/ternary short-circuit; division/modulo by zero and non-finite
 *   results are errors. Truthiness is numeric (non-zero).
 */

export class ExpressionError extends Error { }

type Token =
  | { kind: 'num'; value: number }
  | { kind: 'var'; name: string }
  | { kind: 'ident'; name: string }
  | { kind: 'op'; op: string }
  | { kind: 'lparen' }
  | { kind: 'rparen' }
  | { kind: 'comma' }
  | { kind: 'question' }
  | { kind: 'colon' };

const OPERATORS = ['||', '&&', '==', '!=', '<=', '>=', '<', '>', '+', '-', '*', '/', '%', '!'];

const BUILTIN_ARITY: Record<string, number> = {
  abs: 1,
  sqrt: 1,
  min: 2,
  max: 2,
  clamp: 3,
  lerp: 3,
};

function tokenize(input: string): Token[] {
  const tokens: Token[] = [];
  let i = 0;
  const text = input.trim();
  while (i < text.length) {
    const ch = text[i];
    if (ch === ' ' || ch === '\t' || ch === '\n' || ch === '\r') {
      i++;
      continue;
    }
    if (ch === '(') {
      tokens.push({ kind: 'lparen' });
      i++;
      continue;
    }
    if (ch === ')') {
      tokens.push({ kind: 'rparen' });
      i++;
      continue;
    }
    if (ch === ',') {
      tokens.push({ kind: 'comma' });
      i++;
      continue;
    }
    if (ch === '?') {
      tokens.push({ kind: 'question' });
      i++;
      continue;
    }
    if (ch === ':') {
      tokens.push({ kind: 'colon' });
      i++;
      continue;
    }
    if (ch === '$') {
      let j = i + 1;
      if (j >= text.length || !/[A-Za-z_]/.test(text[j])) {
        throw new ExpressionError(`invalid variable name at ${i}`);
      }
      let name = '';
      while (j < text.length && /[A-Za-z0-9_]/.test(text[j])) {
        name += text[j];
        j++;
      }
      tokens.push({ kind: 'var', name });
      i = j;
      continue;
    }
    if (/[0-9.]/.test(ch)) {
      let j = i;
      while (j < text.length && /[0-9.eE+-]/.test(text[j])) {
        // exponent signs belong to the number only right after e/E
        if ((text[j] === '+' || text[j] === '-') && !/[eE]/.test(text[j - 1] ?? '')) {
          break;
        }
        j++;
      }
      const raw = text.slice(i, j);
      const value = Number.parseFloat(raw);
      if (!Number.isFinite(value)) {
        throw new ExpressionError(`invalid number literal: ${raw}`);
      }
      tokens.push({ kind: 'num', value });
      i = j;
      continue;
    }
    if (/[A-Za-z_]/.test(ch)) {
      const word = text.slice(i).match(/^[A-Za-z_][A-Za-z0-9_]*/)?.[0] ?? '';
      if (word === 'true') {
        tokens.push({ kind: 'num', value: 1 });
      } else if (word === 'false') {
        tokens.push({ kind: 'num', value: 0 });
      } else {
        tokens.push({ kind: 'ident', name: word });
      }
      i += word.length;
      continue;
    }
    const op = OPERATORS.find((candidate) => text.startsWith(candidate, i));
    if (op) {
      tokens.push({ kind: 'op', op });
      i += op.length;
      continue;
    }
    throw new ExpressionError(`unexpected character '${ch}' at ${i}`);
  }
  return tokens;
}

/**
 * Evaluate an EFF expression against declared variables.
 * Returns a number; truthiness is the caller's decision (non-zero = true).
 */
export function evaluateExpression(input: string, variables: Record<string, number>): number {
  const tokens = tokenize(input);
  let pos = 0;

  const peek = (): Token | undefined => tokens[pos];
  const takeOp = (ops: string[]): string | null => {
    const token = peek();
    if (token?.kind === 'op' && ops.includes(token.op)) {
      pos++;
      return token.op;
    }
    return null;
  };

  const variableValue = (name: string): number => {
    if (!(name in variables)) {
      throw new ExpressionError(`undeclared variable $${name}`);
    }
    const value = variables[name];
    if (!Number.isFinite(value)) {
      throw new ExpressionError(`non-finite variable $${name}`);
    }
    return value;
  };

  const assertFinite = (value: number): number => {
    if (!Number.isFinite(value)) {
      throw new ExpressionError('non-finite expression result');
    }
    return value;
  };

  function evalBuiltin(name: string, args: number[], active: boolean): number {
    if (!active) {
      return 0;
    }
    switch (name) {
      case 'abs':
        return assertFinite(Math.abs(args[0]));
      case 'sqrt':
        if (args[0] < 0) {
          throw new ExpressionError('sqrt of negative number');
        }
        return assertFinite(Math.sqrt(args[0]));
      case 'min':
        return assertFinite(Math.min(args[0], args[1]));
      case 'max':
        return assertFinite(Math.max(args[0], args[1]));
      case 'clamp':
        return assertFinite(Math.min(Math.max(args[0], args[1]), args[2]));
      case 'lerp':
        return assertFinite(args[0] + (args[1] - args[0]) * args[2]);
      default:
        throw new ExpressionError(`unknown function: ${name}`);
    }
  }

  function parsePrimary(active: boolean): number {
    const token = peek();
    if (!token) {
      throw new ExpressionError('unexpected end of expression');
    }
    if (token.kind === 'num') {
      pos++;
      return token.value;
    }
    if (token.kind === 'var') {
      pos++;
      return variableValue(token.name);
    }
    if (token.kind === 'ident') {
      pos++;
      if (peek()?.kind !== 'lparen') {
        throw new ExpressionError(`unknown literal: ${token.name}`);
      }
      const expectedArity = BUILTIN_ARITY[token.name];
      if (expectedArity === undefined) {
        throw new ExpressionError(`unknown function: ${token.name}`);
      }
      pos++; // consume '('
      const args: number[] = [];
      if (peek()?.kind !== 'rparen') {
        for (; ;) {
          args.push(parseTernary(active));
          if (peek()?.kind === 'comma') {
            pos++;
            continue;
          }
          break;
        }
      }
      if (peek()?.kind !== 'rparen') {
        throw new ExpressionError('missing closing parenthesis');
      }
      pos++; // consume ')'
      if (args.length !== expectedArity) {
        throw new ExpressionError(
          `function ${token.name} expects ${expectedArity} argument(s), got ${args.length}`,
        );
      }
      return evalBuiltin(token.name, args, active);
    }
    if (token.kind === 'lparen') {
      pos++;
      const value = parseTernary(active);
      if (peek()?.kind !== 'rparen') {
        throw new ExpressionError('missing closing parenthesis');
      }
      pos++;
      return value;
    }
    throw new ExpressionError('unexpected token in primary position');
  }

  function parseUnary(active: boolean): number {
    const op = takeOp(['!', '-', '+']);
    if (op === '!') {
      return parseUnary(active) === 0 ? 1 : 0;
    }
    if (op === '-') {
      const value = parseUnary(active);
      return active ? assertFinite(-value) : 0;
    }
    if (op === '+') {
      return parseUnary(active);
    }
    return parsePrimary(active);
  }

  function parseMultiplicative(active: boolean): number {
    let left = parseUnary(active);
    for (; ;) {
      const op = takeOp(['*', '/', '%']);
      if (!op) {
        return left;
      }
      const right = parseUnary(active);
      if (!active) {
        left = 0;
        continue;
      }
      if ((op === '/' || op === '%') && right === 0) {
        throw new ExpressionError('division by zero');
      }
      left = assertFinite(op === '*' ? left * right : op === '/' ? left / right : left % right);
    }
  }

  function parseAdditive(active: boolean): number {
    let left = parseMultiplicative(active);
    for (; ;) {
      const op = takeOp(['+', '-']);
      if (!op) {
        return left;
      }
      const right = parseMultiplicative(active);
      left = active ? assertFinite(op === '+' ? left + right : left - right) : 0;
    }
  }

  function parseComparison(active: boolean): number {
    let left = parseAdditive(active);
    for (; ;) {
      const op = takeOp(['<=', '>=', '<', '>']);
      if (!op) {
        return left;
      }
      const right = parseAdditive(active);
      left = active
        ? (op === '<' ? left < right : op === '>' ? left > right : op === '<=' ? left <= right : left >= right) ? 1 : 0
        : 0;
    }
  }

  function parseEquality(active: boolean): number {
    let left = parseComparison(active);
    for (; ;) {
      const op = takeOp(['==', '!=']);
      if (!op) {
        return left;
      }
      const right = parseComparison(active);
      left = active ? (op === '==' ? left === right : left !== right) ? 1 : 0 : 0;
    }
  }

  function parseAnd(active: boolean): number {
    let left = parseEquality(active);
    for (; ;) {
      if (!takeOp(['&&'])) {
        return left;
      }
      if (!active || left === 0) {
        // short-circuit: still parse for syntax validity, skip evaluation
        parseEquality(false);
        left = 0;
      } else {
        left = parseEquality(true) !== 0 ? 1 : 0;
      }
    }
  }

  function parseOr(active: boolean): number {
    let left = parseAnd(active);
    for (; ;) {
      if (!takeOp(['||'])) {
        return left;
      }
      if (!active || left !== 0) {
        parseAnd(false);
        left = active ? 1 : 0;
      } else {
        left = parseAnd(true) !== 0 ? 1 : 0;
      }
    }
  }

  function parseTernary(active: boolean): number {
    const cond = parseOr(active);
    if (peek()?.kind !== 'question') {
      return cond;
    }
    pos++; // consume '?'
    const takeThen = active && cond !== 0;
    const thenValue = parseTernary(takeThen);
    if (peek()?.kind !== 'colon') {
      throw new ExpressionError('missing colon in ternary expression');
    }
    pos++; // consume ':'
    const elseValue = parseTernary(active && !takeThen);
    return active ? (takeThen ? thenValue : elseValue) : 0;
  }

  const result = parseTernary(true);
  if (pos !== tokens.length) {
    throw new ExpressionError('unexpected trailing tokens');
  }
  return result;
}

/** Convenience truthiness wrapper for Part.visible expressions. */
export function evaluateVisibility(expression: string, variables: Record<string, number>): boolean {
  const trimmed = expression.trim();
  if (!trimmed) {
    return true;
  }
  return evaluateExpression(trimmed, variables) !== 0;
}
