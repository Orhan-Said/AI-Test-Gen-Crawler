# Demo site

Five static pages for running the crawler with no network access:

| Path | What it has |
|------|-------------|
| `/` | navigation, headings, an image without alt text, an external link, a button |
| `/about/` | navigation, links to `/about/team/` and `/private/` |
| `/about/team/` | one heading and a link home (depth 2 from `/`) |
| `/login/` | a form with two required fields, a select and a submit button |
| `/private/` | disallowed by `robots.txt`, so it is never crawled |

Serve it with `python -m http.server 8765 --directory devtools/demo_site`.
