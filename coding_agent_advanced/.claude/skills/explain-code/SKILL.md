---
name: explain-code
description: Explain a line or snippet of Python from this repo to a learner in plain English, tied to the surrounding code. Use when the user asks what a line means, why it's there, or says they don't understand some code.
argument-hint: <file:line> <snippet>
---

# Explain a line of code

The reader is learning Python by building this coding agent. They're comfortable with
loops, functions, lists and dicts, but not with how variables point to objects. Answers
that open with terminology don't land; answers that open with the *purpose* do.

## Before you write

1. **Read the whole function** that contains the line, plus every helper method and
   module constant it uses. Never explain from the snippet alone: what happens if the
   line changes depends on the rest of the code.
2. **Cover every operation on the line**, not just the part the user pasted. For
   `x[:] = sorted(...)`, explain both the `[:]` and the `sorted`.
3. **Run your example** with `python3 -I -c '...'` and copy the real output into the
   comments. Never write output you haven't seen.

## Answer structure

1. **First sentence, in bold**: what the line is *for*, in plain English, with no code.
2. **One everyday analogy**, if the idea is about how Python behaves (skip it for
   simple string or number operations).
3. **One tiny example**: 8 lines at most, with printed output shown in comments.
4. **"In your code"**: what this line does in this function, using the real names,
   with a `file.py:line` reference.
5. **"If you changed it"**: the concrete consequence, and it must be true for this
   code, given the checks that run elsewhere.

## Don't

- Use jargon without a plain definition in the same sentence ("slice", "shallow copy",
  "rebind", "in place", "mutate", "iterable").
- Explain uses of the syntax that this code doesn't use.
- Use tables.
- Go over 250 words.

## Example

See `examples.md` for the style to copy.
