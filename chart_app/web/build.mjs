import { build } from "esbuild";
import { mkdir, readFile, writeFile, copyFile } from "node:fs/promises";

await mkdir("dist", { recursive: true });
for (const name of ["host", "card", "operations"]) {
  const output = await build({
    entryPoints: [name + ".js"],
    bundle: true,
    minify: true,
    write: false,
  });
  if (name === "host") {
    await writeFile("dist/host.js", output.outputFiles[0].contents);
    await copyFile("host.html", "dist/host.html");
  } else {
    const template = await readFile(name + ".html", "utf8");
    const script = output.outputFiles[0].text.replace(
      /<\/script/gi,
      "<\\/script",
    );
    await writeFile(
      "dist/" + name + ".html",
      template.replace(
        "<!-- bundle -->",
        () => "<script>" + script + "</script>",
      ),
    );
  }
}
