# -*- coding: utf-8 -*-
"""
Tabelas de especies para engenharia de fatores (nostalgia / iconicidade).

Permite flagar cada carta por grupos que a hipotese sugere terem premio:
  - Gen 1 (os 151 originais)   -> nostalgia
  - Lendarios / Miticos        -> raridade de personagem
  - Eeveelutions               -> favoritos de colecionador
  - Starters                   -> iconicos
  - Pseudo-lendarios           -> populares competitivo/colecao

Casamento por substring no nome da carta (ex.: "Dark Charizard", "M Rayquaza EX",
"Blaine's Charizard", "Alolan Raichu" -> Charizard/Rayquaza/Raichu).
"""
from __future__ import annotations

import re

GEN1 = [
    "Bulbasaur", "Ivysaur", "Venusaur", "Charmander", "Charmeleon", "Charizard",
    "Squirtle", "Wartortle", "Blastoise", "Caterpie", "Metapod", "Butterfree",
    "Weedle", "Kakuna", "Beedrill", "Pidgey", "Pidgeotto", "Pidgeot", "Rattata",
    "Raticate", "Spearow", "Fearow", "Ekans", "Arbok", "Pikachu", "Raichu",
    "Sandshrew", "Sandslash", "Nidoran", "Nidorina", "Nidoqueen", "Nidorino",
    "Nidoking", "Clefairy", "Clefable", "Vulpix", "Ninetales", "Jigglypuff",
    "Wigglytuff", "Zubat", "Golbat", "Oddish", "Gloom", "Vileplume", "Paras",
    "Parasect", "Venonat", "Venomoth", "Diglett", "Dugtrio", "Meowth", "Persian",
    "Psyduck", "Golduck", "Mankey", "Primeape", "Growlithe", "Arcanine",
    "Poliwag", "Poliwhirl", "Poliwrath", "Abra", "Kadabra", "Alakazam", "Machop",
    "Machoke", "Machamp", "Bellsprout", "Weepinbell", "Victreebel", "Tentacool",
    "Tentacruel", "Geodude", "Graveler", "Golem", "Ponyta", "Rapidash",
    "Slowpoke", "Slowbro", "Magnemite", "Magneton", "Farfetch", "Doduo",
    "Dodrio", "Seel", "Dewgong", "Grimer", "Muk", "Shellder", "Cloyster",
    "Gastly", "Haunter", "Gengar", "Onix", "Drowzee", "Hypno", "Krabby",
    "Kingler", "Voltorb", "Electrode", "Exeggcute", "Exeggutor", "Cubone",
    "Marowak", "Hitmonlee", "Hitmonchan", "Lickitung", "Koffing", "Weezing",
    "Rhyhorn", "Rhydon", "Chansey", "Tangela", "Kangaskhan", "Horsea", "Seadra",
    "Goldeen", "Seaking", "Staryu", "Starmie", "Mr. Mime", "Scyther", "Jynx",
    "Electabuzz", "Magmar", "Pinsir", "Tauros", "Magikarp", "Gyarados", "Lapras",
    "Ditto", "Eevee", "Vaporeon", "Jolteon", "Flareon", "Porygon", "Omanyte",
    "Omastar", "Kabuto", "Kabutops", "Aerodactyl", "Snorlax", "Articuno",
    "Zapdos", "Moltres", "Dratini", "Dragonair", "Dragonite", "Mewtwo", "Mew",
]

LEGENDARY = [
    "Articuno", "Zapdos", "Moltres", "Mewtwo", "Lugia", "Ho-Oh", "Ho-oh",
    "Raikou", "Entei", "Suicune", "Regirock", "Regice", "Registeel", "Latias",
    "Latios", "Kyogre", "Groudon", "Rayquaza", "Dialga", "Palkia", "Giratina",
    "Heatran", "Regigigas", "Cresselia", "Reshiram", "Zekrom", "Kyurem",
    "Cobalion", "Terrakion", "Virizion", "Xerneas", "Yveltal", "Zygarde",
    "Tapu Koko", "Tapu Lele", "Tapu Bulu", "Tapu Fini", "Solgaleo", "Lunala",
    "Necrozma", "Zacian", "Zamazenta", "Eternatus", "Calyrex", "Koraidon",
    "Miraidon", "Regieleki", "Regidrago", "Glastrier", "Spectrier", "Enamorus",
    "Ogerpon", "Terapagos", "Kubfu", "Urshifu",
]

MYTHICAL = [
    "Mew", "Celebi", "Jirachi", "Deoxys", "Manaphy", "Phione", "Darkrai",
    "Shaymin", "Arceus", "Victini", "Keldeo", "Meloetta", "Genesect", "Diancie",
    "Hoopa", "Volcanion", "Magearna", "Marshadow", "Zeraora", "Meltan",
    "Melmetal", "Zarude", "Pecharunt",
]

EEVEELUTIONS = [
    "Eevee", "Vaporeon", "Jolteon", "Flareon", "Espeon", "Umbreon", "Leafeon",
    "Glaceon", "Sylveon",
]

STARTERS = [
    "Bulbasaur", "Ivysaur", "Venusaur", "Charmander", "Charmeleon", "Charizard",
    "Squirtle", "Wartortle", "Blastoise", "Chikorita", "Bayleef", "Meganium",
    "Cyndaquil", "Quilava", "Typhlosion", "Totodile", "Croconaw", "Feraligatr",
    "Treecko", "Grovyle", "Sceptile", "Torchic", "Combusken", "Blaziken",
    "Mudkip", "Marshtomp", "Swampert", "Turtwig", "Grotle", "Torterra",
    "Chimchar", "Monferno", "Infernape", "Piplup", "Prinplup", "Empoleon",
    "Snivy", "Servine", "Serperior", "Tepig", "Pignite", "Emboar", "Oshawott",
    "Dewott", "Samurott", "Chespin", "Quilladin", "Chesnaught", "Fennekin",
    "Braixen", "Delphox", "Froakie", "Frogadier", "Greninja", "Rowlet",
    "Dartrix", "Decidueye", "Litten", "Torracat", "Incineroar", "Popplio",
    "Brionne", "Primarina", "Grookey", "Thwackey", "Rillaboom", "Scorbunny",
    "Raboot", "Cinderace", "Sobble", "Drizzile", "Inteleon", "Sprigatito",
    "Floragato", "Meowscarada", "Fuecoco", "Crocalor", "Skeledirge", "Quaxly",
    "Quaxwell", "Quaquaval",
]

PSEUDO_LEGENDARY = [
    "Dragonite", "Tyranitar", "Salamence", "Metagross", "Garchomp", "Hydreigon",
    "Goodra", "Kommo-o", "Dragapult", "Baxcalibur",
]


def _build_matcher(names):
    # ordena por tamanho (casa o nome mais longo primeiro) e escapa regex
    uniq = sorted(set(names), key=len, reverse=True)
    pats = [re.escape(n.lower().replace("'", "")) for n in uniq]
    return re.compile(r"(?:" + "|".join(pats) + r")")


_MATCHERS = {
    "gen1": _build_matcher(GEN1),
    "legendary": _build_matcher(LEGENDARY),
    "mythical": _build_matcher(MYTHICAL),
    "eeveelution": _build_matcher(EEVEELUTIONS),
    "starter": _build_matcher(STARTERS),
    "pseudo_legendary": _build_matcher(PSEUDO_LEGENDARY),
}


def flags_for(card_name: str) -> dict:
    """Retorna flags 0/1 de cada grupo para o nome da carta."""
    n = (card_name or "").lower().replace("'", "")
    return {f"is_{k}": int(bool(m.search(n))) for k, m in _MATCHERS.items()}
