# Markdown Conversion Instructions

This project converts Typst documentation from `content/**/*.typ` into Markdown.

## Prerequisites

Make sure these commands are available:

```bash
python3 --version
typst --version
pandoc --version
```

## Run the Conversion

From the project root, run:

```bash
bash scripts/run_pipeline.sh
```

The script writes the final Markdown output to a temporary directory like:

```text
/tmp/typst-final-XXXXXX
```

The exact path is printed at the end of the run:

```text
Output: /tmp/typst-final-XXXXXX
```

## Write Output to `MARKDOWN_CONVERSION/`

To store the generated Markdown files in the project root, copy the final output directory:

```bash
rm -rf MARKDOWN_CONVERSION
mkdir MARKDOWN_CONVERSION
cp -R /tmp/typst-final-XXXXXX/. MARKDOWN_CONVERSION/
```

Replace `/tmp/typst-final-XXXXXX` with the path printed by the pipeline.

## Expected Result

A successful run should report:

```text
56 OK, 0 FAIL
```

The final Markdown tree should contain 57 `.md` files. The source file
`content/reference/library/symbols.typ` is split into:

- `MARKDOWN_CONVERSION/reference/library/sym.md`
- `MARKDOWN_CONVERSION/reference/library/emoji.md`

The intermediate file `scripts/symbol-data.json` is deleted automatically after
post-processing.
