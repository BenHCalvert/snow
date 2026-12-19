import { useEffect, useRef, useState } from "react";
import maplibregl, { GeoJSONSource, Map as MlMap } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import type { Hub, MetricKey, Reachable } from "../types";
import { colorFor } from "../metrics";

// Free vector basemap, no API key: https://openfreemap.org
const STYLE = "https://tiles.openfreemap.org/styles/positron";
// Free elevation tiles for shaded relief, no API key: https://registry.opendata.aws/terrain-tiles/
const TERRAIN_TILES = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png";
const MARKER_OUTLINE = "#1d2329";

/** How far the map has got: "drawing" once created, "drawn" at its first complete render (markers are on), "idle"
 *  once that view's tiles are all in, "failed" with no WebGL or when the basemap style can't load. */
export type MapState = "drawing" | "drawn" | "idle" | "failed";

type Props = {
  hub: Hub;
  sites: Reachable[];
  metric: MetricKey;
  selected: string | null;
  onSelect: (t: string) => void;
  onState?: (s: MapState) => void;
};

export default function SnowMap({ hub, sites, metric, selected, onSelect, onState }: Props) {
  const el = useRef<HTMLDivElement>(null);
  const map = useRef<MlMap | null>(null);
  const ready = useRef(false);
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;
  const onStateRef = useRef(onState);
  onStateRef.current = onState;
  const [noMap, setNoMap] = useState(false);
  const [down, setDown] = useState(false); // the basemap didn't load


  useEffect(() => {
    let m: MlMap;
    try {
      m = new maplibregl.Map({ container: el.current!, style: STYLE, center: [hub.lon, hub.lat], zoom: 6, attributionControl: false });
    } catch (e) {
      // No WebGL (turned off, old GPU, some headless browsers): keep the list and details working without the map.
      console.warn("Map unavailable", e);
      setNoMap(true);
      onStateRef.current?.("failed");
      return;
    }
    onStateRef.current?.("drawing");
    // Before the first draw, an error means the basemap (style, sprite or tiles) didn't load: say so over the blank
    // map; the list keeps working (F35, SRE2-5). Later errors (a missing tile) leave the drawn map as it is.
    m.on("error", (e) => {
      if (ready.current) return;
      console.warn("The basemap didn't load.", e.error);
      setDown(true);
      onStateRef.current?.("failed");
    });
    m.addControl(new maplibregl.AttributionControl({ compact: true }), "bottom-right");
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    m.on("load", () => {
      // Shaded relief sits under roads and labels so the mountains read without crowding the markers.
      m.addSource("terrain", {
        type: "raster-dem",
        tiles: [TERRAIN_TILES],
        encoding: "terrarium",
        tileSize: 256,
        maxzoom: 15,
        attribution: '<a href="https://registry.opendata.aws/terrain-tiles/">Terrain Tiles</a> (USGS 3DEP, SRTM)',
      });
      const firstSymbol = m.getStyle().layers.find((l) => l.type === "symbol")?.id;
      m.addLayer(
        {
          id: "hillshade",
          type: "hillshade",
          source: "terrain",
          paint: {
            "hillshade-exaggeration": 0.35,
            "hillshade-shadow-color": "#5a5f66",
            "hillshade-highlight-color": "#ffffff",
            "hillshade-accent-color": "#5a5f66",
          },
        },
        firstSymbol,
      );
      m.addSource("sites", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      m.addSource("hub", { type: "geojson", data: { type: "FeatureCollection", features: [] } });
      m.addLayer({
        id: "sites",
        type: "circle",
        source: "sites",
        paint: {
          "circle-radius": ["interpolate", ["linear"], ["zoom"], 5, 5, 9, 10],
          "circle-color": ["get", "color"],
          "circle-opacity": ["case", ["get", "stale"], 0.35, 0.95],
          "circle-stroke-width": ["case", ["get", "sel"], 3, 1.25],
          "circle-stroke-color": MARKER_OUTLINE,
          "circle-stroke-opacity": ["case", ["get", "stale"], 0.35, ["get", "sel"], 1, 0.75],
        },
      });
      m.addLayer({
        id: "hub",
        type: "circle",
        source: "hub",
        paint: { "circle-radius": 7, "circle-color": "#1d2329", "circle-stroke-width": 3, "circle-stroke-color": "#fff" },
      });
      m.on("click", "sites", (e) => {
        const t = e.features?.[0]?.properties?.t;
        if (t) onSelectRef.current(t);
      });
      m.on("mouseenter", "sites", () => (m.getCanvas().style.cursor = "pointer"));
      m.on("mouseleave", "sites", () => (m.getCanvas().style.cursor = ""));
      ready.current = true;
      setDown(false);
      m.fire("data-ready");
      onStateRef.current?.("drawn");
      m.once("idle", () => onStateRef.current?.("idle"));
    });
    map.current = m;
    return () => m.remove();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Push data into the map whenever inputs change.
  useEffect(() => {
    const m = map.current;
    if (!m) return;
    const update = () => {
      (m.getSource("sites") as GeoJSONSource).setData({
        type: "FeatureCollection",
        features: sites.map((s) => ({
          type: "Feature",
          geometry: { type: "Point", coordinates: [s.lon, s.lat] },
          properties: { t: s.t, color: colorFor(metric, s), stale: s.stale, sel: s.t === selected },
        })),
      });
      (m.getSource("hub") as GeoJSONSource).setData({
        type: "Feature",
        geometry: { type: "Point", coordinates: [hub.lon, hub.lat] },
        properties: {},
      });
    };
    if (ready.current) update();
    else m.once("data-ready", update);
  }, [sites, metric, selected, hub]);

  // Re-frame the map when the hub or the reachable set changes size.
  useEffect(() => {
    const m = map.current;
    if (!m || sites.length === 0) return;
    const b = new maplibregl.LngLatBounds([hub.lon, hub.lat], [hub.lon, hub.lat]);
    sites.forEach((s) => b.extend([s.lon, s.lat]));
    m.fitBounds(b, { padding: 40, maxZoom: 8, duration: 600 });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hub.id, sites.length]);

  return (
    <div ref={el} className="map" aria-label="Map of SNOTEL sites">
      {noMap && <p className="map-off muted">The map needs WebGL, which this browser has turned off. The list still works.</p>}
      {down && !noMap && <p className="map-off muted">The map couldn't load: the map service didn't answer. The list still works.</p>}
    </div>
  );
}
