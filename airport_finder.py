import csv
import json
import sys
from typing import Dict, List, Optional

import click
import requests

class Runway:
    def __init__(self):
        
        self._number = None
        self._length = None
        self._width = None
        self._surface = None
        self._displaced_threshold = False
        

    def __str__(self) -> str:
        return f"[{self.number}] {self.length}m x {self.width}m - surface: {self.surface}"
    
    @classmethod
    def from_osm_data(cls, osm_data: Dict):
        runway = cls()
        runway._number = osm_data.get("ref")
        runway._length = osm_data.get("length")
        runway._width = osm_data.get("width")
        runway._surface = osm_data.get("surface") or "Unknown"
        runway._displaced_threshold = osm_data.get("runway") == "displaced_threshold"
        return runway

    def is_displaced_threshold(self):
        return self._displaced_threshold

    @property
    def number(self):
        return self._number
    
    @number.setter
    def number(self, number: str):
        self._number = number
    
    @property
    def length(self):
        return self._length

    @length.setter
    def length(self, length: float):
        self._length = length

    @property
    def width(self):
        return self._width

    @width.setter
    def width(self, width: float):
        self._width = width

    @property
    def surface(self):
        return self._surface

    @surface.setter
    def surface(self, surface: str):
        self._surface = surface

    @property
    def surface_type(self):

        surface_type = {
            "hard": ["asphalt", "concrete", "paved"],
            "soft": ["grass", "gravel", "dirt"],
            "water": ["water"],
            "heli": ["heli"],
            "other": ["other", "Unknown"]
        }

        return [k if self._surface in v else None for k, v in surface_type.items()][0]

class Airport:

    def __init__(self, icao: str, name: str, size: str):
        self.icao = icao
        self.name= name
        self.size = size
        self._runways = []

    def __str__(self) -> str:
        return f"[{self.icao}] {self.name}"

    @property
    def runways(self):
        return self._runways

    def add_runway(self, runway: Runway):
        self._runways.append(runway)


class AirportFinder:
    """Find airport information from OpenStreetMap using ICAO codes"""
    
    OVERPASS_API_URL = "https://overpass-api.de/api/interpreter"
    
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'AirportFinder/1.0'
        })

    def fuzzy_name_search(self, name: str) -> Optional[Airport]:
        query = f"""
            [out:json][timeout:60];
            nwr["aeroway"="aerodrome"]["name"~"{name}"];
            out body;
        """
        try:
            print(f"Searching \"{name}\" (case sensitive) for airports...")
            response = self.session.post(
                self.OVERPASS_API_URL,
                data={'data': query},
                timeout=60
            )
            airport_data = response.json()
            
        except requests.exceptions.RequestException as e:
            print(f"Error querying Overpass API: {e}")
            return None
        except json.JSONDecodeError as e:
            print(f"Error parsing JSON response: {e}")
            return None

        if not airport_data or 'elements' not in airport_data:
            print(f"No airport data found for {name}")
            return None
        
        found_airports = []
        for elem in airport_data['elements']:
            if elem['tags'].get("aeroway") == "aerodrome":
                airport_name = elem['tags'].get("name")
                airport_icao = elem['tags'].get("icao", "Unknown")
                found_airports.append(f"{airport_name} - [{airport_icao}]")
        
        print(f"Found {len(found_airports)} airports")
        print("\n".join(found_airports))

    def query_airport_raw(self, search_term: str) -> Optional[Dict]:
        query = f"""
            [out:json][timeout:30];
            (
            nwr["aeroway"="aerodrome"]["icao"="{search_term}"];
            nwr["aeroway"="aerodrome"]["name:en"="{search_term}"];
            nwr["aeroway"="aerodrome"]["name"="{search_term}"];
            nwr["aeroway"="aerodrome"]["short_name"="{search_term}"];
            nwr["aeroway"="aerodrome"]["old_name"="{search_term}"];
            nwr["aeroway"="aerodrome"]["alt_name"="{search_term}"];
            );
            out body;
            (._;>;);
            map_to_area -> .a;
            nwr(area.a)["aeroway"="runway"];
            out body geom meta;
        """
        try:
            print(f"Querying {search_term}")
            response = self.session.post(
                self.OVERPASS_API_URL,
                data={'data': query},
                timeout=30
            )
            airport_data = response.json()

        except requests.exceptions.RequestException as e:
            print(f"Error querying Overpass API: {e}")
            return None
        except json.JSONDecodeError as e:
            print(f"Error parsing JSON response: {e}")
            return None

        if not airport_data or 'elements' not in airport_data:
            print(f"No airport data found for {search_term}")
            return None
        
        return airport_data

    def query_airport(self, search_term: str) -> Optional[Airport]:
        airport_data = self.query_airport_raw(search_term)
        if not airport_data:
            return None
        return self.parse_airport_data(airport_data)
    
    def parse_airport_data(self, airport_data: Dict) -> Optional[Airport]:

        elements = airport_data['elements']

        runways = []
        for elem in elements:
            if elem["tags"].get("aeroway") == "runway":
                if not elem["tags"].get("length") and elem.get("bounds"):
                    bounds = elem.get("bounds")
                    lat1 = bounds["minlat"]
                    lon1 = bounds["minlon"]
                    lat2 = bounds["maxlat"]
                    lon2 = bounds["maxlon"]
                    elem["tags"]["length"] = self.haversine_distance(lat1, lon1, lat2, lon2)
                runways.append(elem['tags'])
            if elem["tags"].get("aeroway") == "aerodrome":
                airport = Airport(
                    name = elem['tags'].get("name"),
                    icao = elem['tags'].get("icao"),
                    size = elem['tags'].get("aerodrome") or elem['tags'].get("aerodrome:type"),
                )

        # Group runways by ref (runway number) to combine displaced thresholds
        runways_by_ref: Dict[str, List[Dict]] = {}
        for runway in runways:
            ref = runway.get("ref")
            if not ref:
                continue
            if ref not in runways_by_ref:
                runways_by_ref[ref] = []
            runways_by_ref[ref].append(runway)
        
        # Combine runways with displaced thresholds
        for ref, runway_list in runways_by_ref.items():
            # Find the main runway (not a displaced threshold)
            main_runway = next(
                (runway_data for runway_data in runway_list if runway_data.get("runway") != "displaced_threshold"),
                None,
            )
            displaced_thresholds = [
                runway_data for runway_data in runway_list if runway_data.get("runway") == "displaced_threshold"
            ]

            # Edge case: only displaced thresholds returned → promote the longest one to be the main runway
            if not main_runway and displaced_thresholds:
                promoted = max(
                    displaced_thresholds,
                    key=lambda r: float(r.get("length") or 0),
                ).copy()
                promoted.pop("runway", None)
                main_runway = promoted
            
            # If we have a main runway, combine it with displaced thresholds
            if main_runway:
                main_length = main_runway.get("length")
                combined_length = int(main_length) if main_length is not None else 0
                # Sum lengths from displaced thresholds
                for dt in displaced_thresholds:
                    dt_length = dt.get("length")
                    combined_length += int(dt_length) if dt_length is not None else 0
                
                # Update the main runway with combined length
                main_runway["length"] = combined_length
                airport.add_runway(Runway.from_osm_data(main_runway))
            # If no main runway but we have displaced thresholds, skip them
            # (displaced thresholds without a main runway shouldn't be added)
        
        return airport

    @staticmethod
    def haversine_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> float:

        from math import radians, sin, cos, sqrt, atan2

        # Radius of Earth in meters
        R = 6371000

        phi1 = radians(lat1)
        phi2 = radians(lat2)
        delta_phi = radians(lat2 - lat1)
        delta_lambda = radians(lon2 - lon1)

        a = sin(delta_phi / 2) ** 2 + cos(phi1) * cos(phi2) * sin(delta_lambda / 2) ** 2
        c = 2 * atan2(sqrt(a), sqrt(1 - a))

        return round(R * c)

def _print_airport_details(airport: Airport):
    print(f"Airport Name: {airport.name}")
    print(f"ICAO: {airport.icao}")
    print(f"Type/Size: {airport.size}")
    print(f"Number of Runways: {len(airport.runways)}")
    if airport.runways:
        for runway in airport.runways:
            print(runway)

@click.group()
def cli():
    """Airport Finder command-line interface."""

@cli.command()
@click.argument("search_term")
def search(search_term: str):
    """Retrieve airport details by ICAO or given name."""
    airport_finder = AirportFinder()
    airport = airport_finder.query_airport(search_term.strip())

    if airport is None:
        click.echo(f"No data found for '{search_term}'", err=True)
        sys.exit(1)

    _print_airport_details(airport)

@cli.command()
@click.argument("name")
def fuzzy(name: str):
    """Perform a fuzzy airport name search (case sensitive, slower)."""
    airport_finder = AirportFinder()
    airport_finder.fuzzy_name_search(name.strip())


if __name__ == "__main__":
    cli()