import fs from "node:fs/promises";
import path from "node:path";
import * as XNB from "./node_modules/xnb/dist/xnb.module.js";
import * as StardewPlugin from "./node_modules/xnb/dist/plugins/stardewvalley/index.module.js";

const { unpackToFiles, addReaders } = XNB;

// Register Stardew Valley readers (and schemes/enums if supported by this build)
if (typeof addReaders === "function" && StardewPlugin.readers) {
  addReaders(StardewPlugin.readers);
}
if (typeof XNB.addSchemes === "function" && StardewPlugin.schemes) {
  XNB.addSchemes(StardewPlugin.schemes);
}
if (typeof XNB.addEnums === "function" && StardewPlugin.enums) {
  XNB.addEnums(StardewPlugin.enums);
}

function readPngSize(buf) {
  if (!buf || buf.length < 24) return { width: null, height: null };
  // Check PNG signature 89 50 4E 47 0D 0A 1A 0A
  if (
    buf[0] === 0x89 &&
    buf[1] === 0x50 &&
    buf[2] === 0x4e &&
    buf[3] === 0x47
  ) {
    const view = new DataView(buf.buffer, buf.byteOffset, buf.byteLength);
    return {
      width: view.getUint32(16, false),
      height: view.getUint32(20, false),
    };
  }
  return { width: null, height: null };
}

async function unpackOne(item, outputDir) {
  const { id, path: xnbPath } = item;
  try {
    const rawBuf = await fs.readFile(xnbPath);
    const files = await unpackToFiles(rawBuf, {
      contentOnly: true,
      fileName: id,
    });
    if (!files || files.length === 0) {
      return { id, path: xnbPath, ok: false, error: "empty_unpack_result" };
    }

    // Prefer png, tbin, json, or first file
    let chosen = files[0];
    for (const f of files) {
      const ext = (f.extension || "").toLowerCase();
      if (ext === "png" || ext === "tbin") {
        chosen = f;
        break;
      }
    }

    const ext = (chosen.extension || "bin").toLowerCase().replace(/^\./, "");
    let bytes;
    if (chosen.data instanceof Uint8Array) {
      bytes = chosen.data;
    } else if (typeof chosen.data === "string") {
      bytes = Buffer.from(chosen.data, "utf-8");
    } else if (chosen.data && typeof chosen.data.arrayBuffer === "function") {
      bytes = new Uint8Array(await chosen.data.arrayBuffer());
    } else {
      bytes = Buffer.from(JSON.stringify(chosen.data ?? ""), "utf-8");
    }

    const outName = `${id}.${ext}`;
    const outPath = path.join(outputDir, outName);
    await fs.writeFile(outPath, bytes);

    const res = {
      id,
      path: xnbPath,
      ok: true,
      extension: ext,
      outputFile: outPath,
      width: null,
      height: null,
      jsonKeyCount: null,
      jsonSampleKeys: [],
      jsonSampleValues: [],
      error: null,
    };

    if (ext === "png") {
      const { width, height } = readPngSize(bytes);
      res.width = width;
      res.height = height;
    } else if (ext === "json") {
      try {
        const text = Buffer.from(bytes).toString("utf-8");
        const parsed = JSON.parse(text);
        if (parsed && typeof parsed === "object" && !Array.isArray(parsed)) {
          const keys = Object.keys(parsed);
          res.jsonKeyCount = keys.length;
          res.jsonSampleKeys = keys.slice(0, 12);
          res.jsonSampleValues = keys
            .slice(0, 5)
            .map((k) => String(parsed[k]).slice(0, 120));
        }
      } catch {
        // non-standard json content, ignore preview
      }
    }
    return res;
  } catch (err) {
    return {
      id,
      path: xnbPath,
      ok: false,
      extension: null,
      outputFile: null,
      width: null,
      height: null,
      jsonKeyCount: null,
      jsonSampleKeys: [],
      jsonSampleValues: [],
      error: err instanceof Error ? err.message : String(err),
    };
  }
}

async function main() {
  const reqPath = process.argv[2];
  if (!reqPath) {
    console.error("Usage: node unpack_batch.mjs <request.json>");
    process.exit(2);
  }
  const reqRaw = await fs.readFile(reqPath, "utf-8");
  const req = JSON.parse(reqRaw);
  const outputDir = req.outputDir;
  const files = Array.isArray(req.files) ? req.files : [];
  await fs.mkdir(outputDir, { recursive: true });

  const results = [];
  for (const item of files) {
    results.push(await unpackOne(item, outputDir));
  }

  const outJson = JSON.stringify({ results });
  if (req.resultPath) {
    await fs.writeFile(req.resultPath, outJson, "utf-8");
  } else {
    process.stdout.write(outJson);
  }
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
