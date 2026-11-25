from outline_gen.runtime.tokenization import count_text_tokens, token_spans
"""Readable table variants; native exports stay unchanged for inspection."""

from html import escape
from html.parser import HTMLParser
from dataclasses import replace
import re
from .models import Table, CellPart


class CleanHTML(HTMLParser):
    allowed = {
        "table",
        "thead",
        "tbody",
        "tfoot",
        "tr",
        "td",
        "th",
        "p",
        "br",
        "ul",
        "ol",
        "li",
        "strong",
        "em",
        "caption",
    }

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        elif not self.hidden and tag in self.allowed:
            attr = "".join(
                f' {k}="{escape(v,quote=True)}"'
                for k, v in attrs
                if k in {"rowspan", "colspan"} and v and v.isdigit()
            )
            self.parts.append(f"<{tag}{attr}>")

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        elif not self.hidden and tag in self.allowed and tag != "br":
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(escape(data))


def clean_html(value):
    parser = CleanHTML()
    parser.feed(value)
    return "".join(parser.parts)


def compact_md(value):
    result = []
    for line in value.splitlines():
        if line.lstrip().startswith("|"):
            cells = re.split(r"(?<!\\)\|", line.strip())[1:-1]
            cells = [
                ("---" if re.fullmatch(r":?-{2,}:?", c.strip()) else c.strip())
                for c in cells
            ]
            line = "| " + " | ".join(cells) + " |"
        result.append(line)
    return "\n".join(result)


def cell_content(cell, fmt, *, full_grid=False):
    if not cell.parts:
        if fmt == "html":
            return "<br>".join(escape(p) for p in cell.paragraphs)
        return "\n".join(cell.paragraphs)
    pieces = []
    for part in cell.parts:
        if part.kind == "text":
            pieces.append(escape(part.text) if fmt == "html" else part.text)
        elif part.table is not None:
            nested = (
                generated_html(part.table, full_grid=True)
                if full_grid
                else render_table(part.table, fmt, native=False)
            )
            pieces.append(
                nested
                if fmt == "html"
                else "\n[单元格内表格]\n" + nested + "\n[单元格内表格结束]\n"
            )
    return ("<br>" if fmt == "html" else "\n").join(pieces)


def render_cells(cells):
    result = []
    for c in cells:
        label = f"第{c.row+1}行，第{c.col+1}列"
        if c.row_span > 1:
            label += f"，跨至第{c.row+c.row_span}行"
        if c.col_span > 1:
            label += f"，跨至第{c.col+c.col_span}列"
        if c.column_header:
            label += "，列标题"
        if c.row_header:
            label += "，行标题"
        result.append(label + "：\n" + cell_content(c, "text"))
    return "\n\n".join(result)


def generated_html(table, *, full_grid=False):
    by_row = {}
    for cell in table.cells:
        by_row.setdefault(cell.row, {})[cell.col] = cell
    covered = set()
    rows = []
    for r in range(table.rows) if full_grid else sorted({c.row for c in table.cells}):
        cells = []
        anchors = by_row.get(r, {})
        for col in range(table.cols) if full_grid else sorted(anchors):
            c = anchors.get(col)
            if c is None:
                if full_grid and (r, col) not in covered:
                    cells.append("<td></td>")
                continue
            tag = "th" if c.column_header or c.row_header else "td"
            attrs = (f' rowspan="{c.row_span}"' if c.row_span > 1 else "") + (
                f' colspan="{c.col_span}"' if c.col_span > 1 else ""
            )
            content = cell_content(c, "html", full_grid=full_grid)
            cells.append(f"<{tag}{attrs}>{content}</{tag}>")
            if full_grid:
                covered.update(
                    (row, column)
                    for row in range(r, r + c.row_span)
                    for column in range(col, col + c.col_span)
                )
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return "<table>" + "".join(rows) + "</table>"


def render_table(table, fmt, *, native=True):
    nested = any(any(p.kind == "table" for p in c.parts) for c in table.cells)
    repeated_coordinates = len({(c.row, c.col) for c in table.cells}) < len(table.cells)
    if fmt == "text" or repeated_coordinates:
        return render_cells(table.cells)
    if fmt == "html":
        if native and not table.modified and table.html and not nested:
            return clean_html(table.html)
        return generated_html(table)
    if fmt != "md":
        raise ValueError("未知表格输入形式")
    if native and table.markdown and not table.modified and not nested:
        result = compact_md(table.markdown)
    elif nested:
        # Keep the outer cell coordinates explicit around embedded tables.
        result = render_cells(table.cells)
    else:
        grid = {r: [""] * table.cols for r in sorted({c.row for c in table.cells})}
        for c in table.cells:
            grid[c.row][c.col] = (
                cell_content(c, "md").replace("|", "&#124;").replace("\n", "<br>")
            )
        result = "\n".join("| " + " | ".join(row) + " |" for row in grid.values())
    spans = []
    for c in table.cells:
        if c.row_span > 1 or c.col_span > 1:
            spans.append(
                f"第{c.row+1}行第{c.col+1}列覆盖至第{c.row+c.row_span}行第{c.col+c.col_span}列"
            )
    if spans:
        result += "\n合并范围：" + "；".join(spans)
    return result


def table_preview(table):
    return f"""<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(table.id)} 表格预览</title>
<style>
  body {{ margin: 0; padding: 24px; color: #1f2937; background: #f5f7fa;
          font: 15px/1.55 system-ui, sans-serif; }}
  h1 {{ margin: 0 0 4px; font-size: 22px; }}
  p {{ margin: 0 0 16px; color: #475569; }}
  .table {{ overflow-x: auto; background: white; border: 1px solid #cbd5e1; }}
  table {{ border-collapse: collapse; width: 100%; }}
  td, th {{ min-width: 3em; padding: 8px 12px; border: 1px solid #cbd5e1;
            text-align: left; vertical-align: top; white-space: pre-wrap;
            overflow-wrap: anywhere; }}
  th {{ background: #e8eef5; }}
  tr:nth-child(even) > td {{ background: #f8fafc; }}
  td > table, th > table {{ margin: 4px 0; }}
</style>
<main>
  <h1>{escape(table.id)} 表格预览</h1>
  <p>{table.rows} 行 · {table.cols} 列</p>
  <div class="table">{generated_html(table, full_grid=True)}</div>
</main>
</html>
"""


def markdown_table(table):
    """Export complete grids and linked child tables from source cells."""
    nested = []

    def escaped(text):
        text = escape(text, quote=False)
        for char, entity in [
            ("|", "&#124;"), ("\\", "&#92;"), ("`", "&#96;"),
            ("*", "&#42;"), ("_", "&#95;"), ("[", "&#91;"), ("]", "&#93;"),
        ]:
            text = text.replace(char, entity)
        return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "<br>")

    def grid(current, path):
        rows = [[""] * current.cols for _ in range(current.rows)]
        occupied = set()
        merged = []
        for cell in current.cells:
            row, col = cell.row, cell.col
            if not (
                0 <= row < current.rows and 0 <= col < current.cols
                and 1 <= cell.row_span <= current.rows - row
                and 1 <= cell.col_span <= current.cols - col
            ):
                raise ValueError(f"{current.id}/{cell.id} 单元格超出表格范围")
            positions = {
                (r, c)
                for r in range(row, row + cell.row_span)
                for c in range(col, col + cell.col_span)
            }
            if occupied & positions:
                raise ValueError(f"{current.id}/{cell.id} 单元格范围重叠")
            occupied.update(positions)
            if cell.parts:
                content = []
                for index, part in enumerate(cell.parts):
                    if part.kind == "text":
                        content.append(escaped(part.text))
                    elif part.table is not None:
                        child_path = f"{path}-{cell.id}-{index + 1}"
                        label = f"{cell.id} 子表 {index + 1}"
                        content.append(f"[{label}](#table-{child_path})")
                        nested.append((part.table, child_path, label))
                rows[row][col] = "<br>".join(content)
            else:
                rows[row][col] = escaped("\n".join(cell.paragraphs))
            if cell.row_span > 1 or cell.col_span > 1:
                merged.append(
                    f"第{row + 1}行第{col + 1}列 → "
                    f"第{row + cell.row_span}行第{col + cell.col_span}列"
                )
        header = "| " + " | ".join(f"列{i + 1}" for i in range(current.cols)) + " |"
        separator = "| " + " | ".join("---" for _ in range(current.cols)) + " |"
        lines = [header, separator]
        lines.extend("| " + " | ".join(row) + " |" for row in rows)
        if merged:
            lines.extend(["", "合并范围：" + "；".join(merged)])
        return "\n".join(lines)

    result = [grid(table, table.id)]
    index = 0
    while index < len(nested):
        child, path, label = nested[index]
        result.append(f'<a id="table-{path}"></a>\n\n{label}\n\n' + grid(child, path))
        index += 1
    return "\n\n".join(result)


def chunks(table, limit, fmt="text"):
    """Budget actual rendered text, including repeated headers/parent cells."""
    measure = count_text_tokens
    if measure(render_table(table, fmt)) <= limit:
        yield table.cells, []
        return
    units = []
    for c in table.cells:
        if measure(render_cells([c])) <= limit // 2:
            units.append(c)
            continue
        parts = c.parts or [CellPart("text", c.text)]
        for part in parts:
            if part.kind == "table":
                for scope, context in chunks(part.table, max(20, limit // 2), fmt):
                    inner = replace(
                        part.table,
                        cells=context + scope,
                        markdown="",
                        html="",
                        modified=True,
                    )
                    units.append(
                        replace(
                            c, paragraphs=[], parts=[CellPart("table", table=inner)]
                        )
                    )
            else:
                width = max(1, limit // 2 - 100)
                spans = token_spans(part.text, width)
                for start, end in spans:
                    units.append(
                        replace(
                            c, paragraphs=[part.text[start:end]], parts=[]
                        )
                    )

    def repeated(scope):
        row = min(c.row for c in scope)
        ids = {c.id for c in scope}
        return [
            c
            for c in table.cells
            if c.id not in ids
            and (
                c.column_header
                or c.row == 0
                or c.row < row < c.row + c.row_span
                or (c.row == row and c.col < min(x.col for x in scope))
            )
        ]

    def cost(scope):
        fragment = replace(table, cells=scope, markdown="", html="", modified=True)
        return measure(render_table(fragment, fmt, native=False) + "\n" + render_cells(repeated(scope)))

    scope = []
    for c in units:
        if scope and cost(scope + [c]) > limit:
            yield scope, repeated(scope)
            scope = []
        scope.append(c)
    if scope:
        yield scope, repeated(scope)
