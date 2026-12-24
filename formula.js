"use strict";
// Spreadsheet formulas without eval(): + - * /, comparisons, ranges and SUM AVERAGE MIN MAX COUNT ROUND ABS IF
function evaluate(rows, text, seen = new Set()) {
  const tokens = text.slice(1).toUpperCase().match(/[A-Z]+\d+|[A-Z]+|\d+(\.\d+)?|<>|<=|>=|\S/g) || [];
  let i = 0;
  const take = want => { if (want && tokens[i] !== want) throw new Error("#ERR"); return tokens[i++]; };
  function cell(ref) {
    const [, letters, number] = ref.match(/^([A-Z]+)(\d+)$/);
    const c = [...letters].reduce((n, x) => n * 26 + x.charCodeAt(0) - 64, 0) - 1, r = number - 1;
    const value = (rows[r] || [])[c] || "";
    if (!value.startsWith("=")) return value;
    if (seen.has(ref) || seen.size > 200) throw new Error("#LOOP");
    seen.add(ref);
    const result = evaluate(rows, value, seen);
    seen.delete(ref);
    return result;
  }
  const number = v => { const n = Number(v === "" ? 0 : v); if (Number.isNaN(n)) throw new Error("#VALUE"); return n; };
  function range(from, to) {
    const [, a, r1] = from.match(/^([A-Z]+)(\d+)$/), [, b, r2] = to.match(/^([A-Z]+)(\d+)$/);
    const col = s => [...s].reduce((n, x) => n * 26 + x.charCodeAt(0) - 64, 0);
    const name = n => (n > 26 ? name(Math.floor((n - 1) / 26)) : "") + String.fromCharCode(65 + (n - 1) % 26);
    const out = [];
    for (let r = Math.min(r1, r2); r <= Math.min(500, Math.max(r1, r2)); r++)
      for (let c = Math.min(col(a), col(b)); c <= Math.min(30, Math.max(col(a), col(b))); c++) out.push(cell(name(c) + r));
    return out;
  }
  function primary() {
    const t = take();
    if (t === "-") return -number(primary());
    if (t === "+") return number(primary());
    if (t === "(") { const v = compare(); take(")"); return v; }
    if (/^\d/.test(t || "")) return Number(t);
    if (/^[A-Z]+\d+$/.test(t || "")) return cell(t);
    if (/^[A-Z]+$/.test(t || "")) {
      take("(");
      const args = [];
      while (tokens[i] !== ")") {
        if (/^[A-Z]+\d+$/.test(tokens[i]) && tokens[i + 1] === ":") { const a = take(); take(":"); args.push(...range(a, take())); }
        else args.push(compare());
        if (tokens[i] !== ",") break;
        i++;
      }
      take(")");
      const nums = args.filter(v => v !== "" && !Number.isNaN(Number(v))).map(Number);
      const fns = {SUM: () => nums.reduce((a, b) => a + b, 0), AVERAGE: () => { if (!nums.length) throw new Error("#DIV/0"); return fns.SUM() / nums.length; },
        MIN: () => nums.length ? Math.min(...nums) : 0, MAX: () => nums.length ? Math.max(...nums) : 0, COUNT: () => nums.length,
        ABS: () => Math.abs(number(args[0])), ROUND: () => { const k = 10 ** number(args[1] || 0); return Math.round(number(args[0]) * k) / k; },
        IF: () => number(args[0]) ? args[1] : args[2] ?? 0};
      if (!Object.hasOwn(fns, t)) throw new Error("#NAME");
      return fns[t]();
    }
    throw new Error("#ERR");
  }
  function term() {
    let v = primary();
    while (tokens[i] === "*" || tokens[i] === "/") {
      const op = take(), w = number(primary());
      if (op === "/" && !w) throw new Error("#DIV/0");
      v = op === "*" ? number(v) * w : number(v) / w;
    }
    return v;
  }
  function sum() {
    let v = term();
    while (tokens[i] === "+" || tokens[i] === "-") v = take() === "+" ? number(v) + number(term()) : number(v) - number(term());
    return v;
  }
  function compare() {
    const v = sum(), op = tokens[i];
    const ops = {"=": (a, b) => a === b, "<>": (a, b) => a !== b, "<": (a, b) => a < b, ">": (a, b) => a > b, "<=": (a, b) => a <= b, ">=": (a, b) => a >= b};
    if (!Object.hasOwn(ops, op || "")) return v;
    i++;
    return ops[op](number(v), number(sum())) ? 1 : 0;
  }
  const result = compare();
  if (i < tokens.length) throw new Error("#ERR");
  return result;
}
function shown(rows, text) {
  if (!text.startsWith("=")) return text;
  try {
    const v = evaluate(rows, text);
    return typeof v === "number" ? String(Math.round(v * 1e9) / 1e9) : String(v);
  } catch (e) { return e.message.startsWith("#") ? e.message : "#ERR"; }
}
if (typeof module !== "undefined") module.exports = {shown};
