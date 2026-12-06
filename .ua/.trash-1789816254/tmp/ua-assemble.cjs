#!/usr/bin/env node
const fs = require('fs');

const [graphPath, layersPath, tourPath, outputPath, commitHash] = process.argv.slice(2);
const graph = JSON.parse(fs.readFileSync(graphPath, 'utf8'));
let layers = JSON.parse(fs.readFileSync(layersPath, 'utf8'));
let tour = JSON.parse(fs.readFileSync(tourPath, 'utf8'));
if (!Array.isArray(layers)) layers = layers.layers || [];
if (!Array.isArray(tour)) tour = tour.steps || [];

const knownPrefixes = ['file:', 'config:', 'document:', 'service:', 'pipeline:', 'table:', 'schema:', 'resource:', 'endpoint:'];
const nodeIds = new Set(graph.nodes.map((node) => node.id));
const normalizeId = (value) => {
  if (typeof value !== 'string') return null;
  return knownPrefixes.some((prefix) => value.startsWith(prefix)) ? value : `file:${value}`;
};
const kebab = (value) => String(value || 'unnamed')
  .toLowerCase()
  .replace(/[^a-z0-9]+/g, '-')
  .replace(/^-|-$/g, '');

layers = layers.map((layer) => {
  const rawIds = layer.nodeIds || layer.nodes || [];
  const values = rawIds.map((entry) => typeof entry === 'string' ? entry : entry && entry.id);
  return {
    id: layer.id || `layer:${kebab(layer.name)}`,
    name: layer.name || 'Unnamed Layer',
    description: layer.description || 'No description available',
    nodeIds: [...new Set(values.map(normalizeId).filter((id) => id && nodeIds.has(id)))]
  };
}).filter((layer) => layer.nodeIds.length > 0);

tour = tour.map((step, index) => {
  const values = step.nodeIds || step.nodesToInspect || [];
  const normalized = {
    order: Number.isInteger(step.order) ? step.order : index + 1,
    title: step.title || `Step ${index + 1}`,
    description: step.description || step.whyItMatters || 'No description available',
    nodeIds: [...new Set(values.map(normalizeId).filter((id) => id && nodeIds.has(id)))]
  };
  if (typeof step.languageLesson === 'string' && step.languageLesson) {
    normalized.languageLesson = step.languageLesson;
  }
  return normalized;
}).filter((step) => step.nodeIds.length > 0)
  .sort((a, b) => a.order - b.order)
  .map((step, index) => ({ ...step, order: index + 1 }));

const output = {
  version: '1.0.0',
  project: {
    name: 'ACO-for-ITS',
    languages: ['css', 'html', 'javascript', 'json', 'markdown', 'python', 'sumocfg', 'txt', 'unknown'],
    frameworks: ['FastAPI', 'Uvicorn'],
    description: 'A real-time traffic optimization and navigation system that uses Ant Colony Optimization and Particle Swarm Optimization to dynamically route vehicles through congested urban road networks. It runs on a SUMO traffic simulation with more than 5,000 road edges and thousands of vehicles.',
    analyzedAt: new Date().toISOString(),
    gitCommitHash: commitHash
  },
  nodes: graph.nodes,
  edges: graph.edges,
  layers,
  tour
};

fs.writeFileSync(outputPath, JSON.stringify(output, null, 2));

