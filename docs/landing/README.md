# Alcove landing page

Static, dependency-free landing page (EN/FR toggle, violet brand DA).
It references screenshots in `../assets/` and the mark in `../brand/`,
so serve it from the repository root, e.g. GitHub Pages with source
`main` + `/docs`, then the page lives at `/landing/`.

Local preview:

```sh
python3 -m http.server 8080
# open http://localhost:8080/docs/landing/
```
