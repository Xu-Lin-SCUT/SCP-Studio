const fs = require("fs");
let names =
  "folder-open folder-plus microscope undo-2 redo-2 scan maximize camera columns-2 settings-2 mouse-pointer-2 hand square square-dashed pentagon ruler pen-tool plus minus x chevron-down chevron-up chevron-left chevron-right layers list-filter list checks check file-down download upload save trash-2 pencil eye eye-off circle-help grid-2x2 link unlink crosshair locate-fixed rotate-ccw refresh-cw database scan-line focus search panel-right panel-left text-cursor pipette palette bookmark image sliders-horizontal folder input-file file-json file-check-2 sun moon hard-drive activity external-link ellipsis vertical-line triangle-alert move move-up-right clipboard-list circle-dot".split(
    " ",
  );
let symbols = names
  .map((name) => {
    let path = "node_modules/lucide-static/icons/" + name + ".svg";
    if (!fs.existsSync(path)) return "";
    let file = fs.readFileSync(path, "utf8");
    return (
      '<symbol id="' +
      name +
      '" viewBox="0 0 24 24">' +
      file.split(/<svg[^>]*>/)[1].split("</svg>")[0] +
      "</symbol>"
    );
  })
  .join("");
fs.writeFileSync(
  "web/icons.svg",
  '<svg xmlns="http://www.w3.org/2000/svg">' + symbols + "</svg>",
);
fs.copyFileSync("node_modules/lucide-static/LICENSE", "web/Lucide-LICENSE.txt");
