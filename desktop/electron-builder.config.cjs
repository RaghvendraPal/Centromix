const path = require("node:path");

const serviceDir = process.env.VERGE_SERVICE_DIR || path.join(__dirname, "build", "verge-service");

module.exports = {
  ...require("./package.json").build,
  extraResources: [
    {
      from: serviceDir,
      to: "service",
    },
  ],
};
