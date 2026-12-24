// What docs/look-and-feel.md, "What Kako leaves out", marks: read out of the styles and the components.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { test } from "node:test";

const src = join(import.meta.dirname, "..");
const files = ["app", "components", "lib"]
  .flatMap((dir) =>
    readdirSync(join(src, dir), { recursive: true, encoding: "utf8" }).map((f) => join(dir, f)),
  )
  .filter((f) => /\.(css|tsx?)$/.test(f) && !f.endsWith(".test.ts"));

const LEFT_OUT: { what: string; found: RegExp }[] = [
  { what: "gradient text", found: /background-clip:\s*text|\bbg-clip-text\b/ },
  { what: "blurred glass", found: /backdrop-filter|\bbackdrop-blur/ },
  { what: "small capitals", found: /text-transform:\s*uppercase|(?<![:\w-])uppercase(?=[\s"'`])/ },
  {
    what: "a thick coloured line down one side",
    found:
      /\bborder-l-(emerald|teal|gold|orange|rose|meko)\b|border-left(-color)?:[^;]*var\(--(emerald|teal|gold|orange|rose|meko)\)/,
  },
  { what: "an emoji or a sparkle", found: /\p{Extended_Pictographic}|\bSparkles?\b/u },
];

/** A line without its comment, so a rule can be named where it is kept. */
const code = (line: string) => line.replace(/\/\/ .*|\/\*.*?\*\/|^\s*\*.*/g, "");

test("the look leaves out what makes an interface look generated", () => {
  assert.ok(files.includes(join("app", "globals.css")) && files.length > 40, "the styles and components are read");
  const found = files.flatMap((f) =>
    readFileSync(join(src, f), "utf8")
      .split("\n")
      .flatMap((line, i) =>
        LEFT_OUT.filter((rule) => rule.found.test(code(line))).map((rule) => `${f}:${i + 1} ${rule.what}`),
      ),
  );
  assert.deepEqual(found, []);
});

test("each rule finds the pattern it is for", () => {
  const samples = [
    "  background-clip: text;",
    '<div className="backdrop-blur-md">',
    '<p className="text-xs uppercase tracking-widest">',
    '<div className="border-l-4 border-l-emerald">',
    "<h2>✨ Smart</h2>",
  ];
  samples.forEach((line, i) => assert.match(code(line), LEFT_OUT[i].found));
  assert.doesNotMatch('className="first-letter:uppercase"', LEFT_OUT[2].found);
});
