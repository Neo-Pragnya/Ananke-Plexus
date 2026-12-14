import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import type { AstroIntegration } from "astro";

// Pictures in docs/ that a page links to, not only shows: the terminal walkthroughs get an "Open full size" link,
// because a 100-column terminal cannot be read at phone width. Astro bundles an image it shows, but a plain link
// to a file is left as written, so these folders are copied to /docs/assets/… and remark-doc-links points the
// links there. Only SVGs from these two folders are served this way.
const docsRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../../docs");
const LINKED = ["assets/figures", "assets/flows"];

/** The site path (without base) of a linked docs picture, or undefined when the file is not one. */
export function docAssetRoute(filePath: string): string | undefined {
  const relative = path.relative(docsRoot, filePath).replace(/\\/g, "/");
  if (!relative.toLowerCase().endsWith(".svg")) return undefined;
  if (!LINKED.some((dir) => relative.startsWith(`${dir}/`) && !relative.slice(dir.length + 1).includes("/"))) {
    return undefined;
  }
  return fs.existsSync(path.join(docsRoot, relative)) ? `/docs/${relative}` : undefined;
}

function linkedFiles(): string[] {
  return LINKED.flatMap((dir) => {
    const folder = path.join(docsRoot, dir);
    if (!fs.existsSync(folder)) return [];
    return fs
      .readdirSync(folder)
      .filter((name) => name.toLowerCase().endsWith(".svg"))
      .map((name) => `${dir}/${name}`);
  });
}

export function docAssets(): AstroIntegration {
  return {
    name: "doc-assets",
    hooks: {
      "astro:server:setup": ({ server }) => {
        const base = (process.env.SITE_BASE ?? "/").replace(/\/+$/, "");
        server.middlewares.use((req, res, next) => {
          const url = decodeURIComponent((req.url ?? "").split("?")[0] ?? "");
          const prefix = `${base}/docs/`;
          if (!url.startsWith(prefix)) return next();
          const relative = url.slice(prefix.length);
          if (!linkedFiles().includes(relative)) return next();
          res.setHeader("Content-Type", "image/svg+xml");
          fs.createReadStream(path.join(docsRoot, relative)).pipe(res);
        });
      },
      "astro:build:done": ({ dir }) => {
        const out = fileURLToPath(dir);
        for (const relative of linkedFiles()) {
          const target = path.join(out, "docs", relative);
          fs.mkdirSync(path.dirname(target), { recursive: true });
          fs.copyFileSync(path.join(docsRoot, relative), target);
        }
      },
    },
  };
}
