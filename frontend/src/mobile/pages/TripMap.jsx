// Tracé d'un déplacement sur la carte (employé lui-même et administrateur). Segments estimés en pointillé orange.
import { useEffect, useRef } from 'react'
import maplibregl from 'maplibre-gl'
import 'maplibre-gl/dist/maplibre-gl.css'
import { mapStyle } from './mapStyle'

export default function TripMap({ points, gaps = [] }) {
  const el = useRef(null)
  useEffect(() => {
    const map = new maplibregl.Map({ container: el.current, style: mapStyle(), attributionControl: { compact: true } })
    map.on('load', () => {
      const line = points.map(([lat, lon]) => [lon, lat])
      map.addSource('trace', { type: 'geojson', data: { type: 'Feature', geometry: { type: 'LineString', coordinates: line } } })
      map.addLayer({ id: 'trace', type: 'line', source: 'trace', paint: { 'line-color': '#0066CC', 'line-width': 5 }, layout: { 'line-cap': 'round', 'line-join': 'round' } })
      const gl = (gaps || []).map(g => ({ type: 'Feature', geometry: { type: 'LineString', coordinates: [[g.de[1], g.de[0]], [g.a[1], g.a[0]]] } }))
      map.addSource('gaps', { type: 'geojson', data: { type: 'FeatureCollection', features: gl } })
      map.addLayer({ id: 'gaps', type: 'line', source: 'gaps', paint: { 'line-color': '#D97A00', 'line-width': 4, 'line-dasharray': [2, 2] } })
      new maplibregl.Marker({ color: '#1E9E57' }).setLngLat(line[0]).addTo(map)
      new maplibregl.Marker({ color: '#C8372D' }).setLngLat(line[line.length - 1]).addTo(map)
      const b = line.reduce((bb, c) => bb.extend(c), new maplibregl.LngLatBounds(line[0], line[0]))
      map.fitBounds(b, { padding: 30, duration: 0 })
    })
    return () => map.remove()
  }, [points, gaps])
  return <div ref={el} style={{ height: 260, borderRadius: 12, overflow: 'hidden', marginTop: 10 }} />
}
