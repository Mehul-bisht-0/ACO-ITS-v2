const fs = require('fs');

const [graphPath, layersPath, outputPath] = process.argv.slice(2);
if (!graphPath || !layersPath || !outputPath) {
  console.error('Usage: node ua-tour-prepare.js <graph> <layers> <output>');
  process.exit(1);
}

try {
  const graph = JSON.parse(fs.readFileSync(graphPath, 'utf8'));
  const layerData = JSON.parse(fs.readFileSync(layersPath, 'utf8'));
  const rawLayers = Array.isArray(layerData) ? layerData : (layerData.layers || []);
  const layers = rawLayers.map(({ id, name, description }) => ({ id, name, description }));
  fs.writeFileSync(outputPath, JSON.stringify({
    nodes: graph.nodes || [],
    edges: graph.edges || [],
    layers
  }, null, 2));
} catch (error) {
  console.error(error.stack || String(error));
  process.exit(1);
}
