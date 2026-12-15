# CONFIG.md

## About

This document describes each setting available in `config.json` and how it affects the build process.

### inputDir: string

Defines the directory containing your source files.

This is where you place and edit your HTML, CSS, JavaScript, and other static assets before they are processed.

### outputDir: string

Defines the directory where compiled files are written.

This is the directory your HTTP server should serve.

### componentsDir: string

Defines the directory containing reusable components used during compilation.

It is recommended to place this outside of `inputDir` to prevent component files from appearing in the final build output.

### textFilesDir: string

Defines the reference directory containing files for TextFile pseudo-components.
While you are able to use absolute paths, you may use relative paths which resolve to this directory instead.

It is recommended to place this outside of `inputDir` to prevent extra text files from appearing in the final build output.

### collections: object (optional)

Render one page per entry in a JSON array. Entries with `"draft": true` are skipped.

```json
"collections": {
    "blog": {
        "data": "blog/entries.json",
        "template": "Blog.PostPage",
        "output": "blog/{slug}/index.html"
    }
}
```

- `data` is a UTF-8 JSON file resolved relative to the config. Keep it and its fragments outside the input, output, and backup directories.
- `template` names a component in `componentsDir`.
- `output` is relative to `outputDir` and uses a configured build extension. Each `{field}` takes a lowercase ASCII slug. Paths and URLs must be unique, and `baseAddress` must be an absolute HTTP(S) URL.

Use these directives in collection templates and components:

- `<$ Value:"item.title" />` escapes text for HTML and ordinary quoted text attributes. For links, use `route.url` or `route.canonical`.
- `<$ HtmlFile:"item.bodyFile" />` inserts a trusted UTF-8 `.html` or `.htm` fragment. Cache-bust pseudo-attributes are processed; other Stylus directives remain literal. The file must resolve inside the JSON file's directory. Use web-root-relative asset paths for portable fragments.
- `<$ Each:"blog","Blog.PostCard" />` renders published entries in JSON order, including on ordinary pages. `<$ Each:"item.tags","Blog.Tag" />` loops over an entry array, binding `item` to each element and keeping the article's `route`.

### buildExtensions: array[string]

Specifies a list of file extensions to run through the compiler and HTML auditor.

Example:

```json
"buildExtensions": [".html", ".htm"]
```

### sitemapExtensions: array[string]

Specifies a list of file extensions to run through the sitemap generator.

Example:

```json
"sitemapExtensions": [".html", ".htm"]
```

### indexFiles: array[string]

Specifies a list of special file paths to treat as index files (e.g. "index.html", "index.php").

This only applies to the sitemap generator and canonical URL validation.

Example:

```json
"indexFiles": ["index.html", "index.htm", "index.php"]
```

### generateSitemap: boolean

Controls whether a `/sitemap.xml` file is generated in the root of outputDir.

### sitemapLastmod: boolean (optional)

Include modification timestamps in sitemap entries. Defaults to `true`.
Set to `false` to omit all `<lastmod>` elements.

### truncateSitemapIndexFiles: boolean

Determines whether index.html is removed from URLs in the generated sitemap.

Examples:

- `false`: `http://localhost/index.html`
- `true`: `http://localhost/`

### sitemapIgnore: array[string]

Specifies a list of HTML file paths to exclude from sitemap generation.

Only applies when `generateSitemap` is enabled.

Example:

```json
"sitemapIgnore": ["/404.html", "/dashboard/index.html"]
```

### baseAddress: string

Specifies the base URL (FQDN) used for:
- Generating the sitemap
- Validating canonical link tags

Example:

```json
"baseAddress": "http://localhost/"
```

### canonicalIgnore: array[string]

Specifies a list of HTML file paths to exclude from canonical tag validation.

Useful for pages that should not appear in search results (e.g., error pages or private sections).

Example:

```json
"canonicalIgnore": ["/404.html", "/dashboard/index.html"]
```

### htmlLang: string

Specifies the expected language value for the `<html lang="...">` attribute.

Ensuring this attribute is set correctly improves accessibility and SEO.
