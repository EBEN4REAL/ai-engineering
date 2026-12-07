# Examples

## Good: `query.casefold() in line.casefold()` (repo_tools.py:124)

> **It asks: does this line contain the search text, ignoring uppercase and lowercase?**
>
> `.casefold()` makes text all lowercase, and `a in b` checks whether `a` appears
> anywhere inside `b`:
>
> ```python
> line = "def Calculate_Total(items):"
> "calculate" in line                        # False  ('c' vs 'C')
> "calculate".casefold() in line.casefold()  # True
> ```
>
> **In your code** ([repo_tools.py:124](repo_tools.py#L124)), `search_code` checks
> every line of every file this way, so the agent finds `Calculate_Total` even when it
> searches for `calculate`.
>
> **If you changed it** to `query in line`, searches would become case-sensitive and
> the agent would miss matches whenever its capitalisation differed from the code's.

## Good: `line[:240]` (repo_tools.py:126)

> **It keeps only the first 240 characters of the line, so one huge line can't flood
> the model.**
>
> ```python
> text = "Hello, world"
> text[:5]     # 'Hello'
> text[:240]   # 'Hello, world'   (shorter than 240, so you get all of it)
> ```
>
> **In your code** ([repo_tools.py:126](repo_tools.py#L126)), each search match is sent
> back to the model. Cutting it to 240 characters means a minified or generated line
> can't fill the context window. The model can still call `read_file` for the full line.
>
> **If you removed it**, a single very long line could fill most of the tool result.
