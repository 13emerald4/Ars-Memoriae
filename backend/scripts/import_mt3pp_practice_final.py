"""Import the CPSC 210 MT3++ Practice Final (Music Organization) deck & 5 Question subdecks under CPSC 210.

Source:
    C:\\Users\\micha\\OneDrive\\Documents\\UBC BCS ICS\\SPAN 321\\Final Exam\\practice-final-starter-workspace.zip

Database note:
    Does NOT override DATABASE_URL; relies on backend/.env via app.db.SessionLocal
    (which points to the live Ars Memoriae database in clever-rutherford).
    Idempotent: creates/updates "MT3++ Practice Final — Music Organization" and its
    5 Question subdecks under "CPSC 210", preserving existing cards and review logs
    in place when counts/positions match, and leaving all other decks untouched.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\import_mt3pp_practice_final.py
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

from sqlalchemy import delete, select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import (  # noqa: E402
    Card,
    CardLesson,
    CardReference,
    CodeGradeAttempt,
    Deck,
    GradingCache,
    Import,
    Note,
    ReviewLog,
    TutorSession,
    User,
)
from app.services.lesson_service import LESSON_MAX_WORDS  # noqa: E402
from app.services.note_service import default_note_type, sync_cards  # noqa: E402
from app.services.tree_service import ensure_tree  # noqa: E402
from scripts.update_cpsc210_la_socratic_lessons import TIERS, validate_lesson_tier  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("import_mt3pp_practice_final")

USER_EMAIL = "michael.r.polley@outlook.com"
ROOT_DECK_NAME = "CPSC 210"
DECK_NAME = "MT3++ Practice Final — Music Organization"
SOURCE_DOC_TITLE = "practice-final-starter-workspace.zip (Music Organization)"
SOURCE_ZIP_PATH = (
    r"C:\Users\micha\OneDrive\Documents\UBC BCS ICS\SPAN 321\Final Exam\practice-final-starter-workspace.zip"
)
TEXTBOOK_SOURCE_TITLE = "Software Construction Textbook.pdf"
TEXTBOOK_PDF_PATH = (
    r"C:\Users\micha\OneDrive\Documents\UBC BCS ICS\CPSC 210\01 Textbook\Software Construction Textbook.pdf"
)

# ── Shared TypeScript building blocks (exact code from practice-final-starter-workspace.zip) ──

TS_ARTIST_READONLY = """\
// --- Provided read-only: src/items/artist.ts ---
import assert from "node:assert";

export class Artist {
\tpublic readonly name: string;
\tpublic readonly formedYear: number;
\tprivate readonly members: string[];

\tpublic constructor(n: string, y: number, ms: string[]) {
\t\tassert(y % 1 === 0, "formed year must be a whole number");
\t\tassert(y >= 1900 && y <= 2026, "formed year must be a valid year from 1900 to now");
\t\tthis.name = n;
\t\tthis.formedYear = y;
\t\tthis.members = ms;
\t}

\tpublic getMembers(): string[] {
\t\tconst ret: string[] = [];
\t\tfor (const m of this.members) {
\t\t\tret.push(m);
\t\t}
\t\treturn ret;
\t}

\tpublic containsMember(member: string): boolean {
\t\treturn this.members.indexOf(member) !== -1;
\t}

\tpublic equals(other: Artist): boolean {
\t\tif (this.name !== other.name) {
\t\t\treturn false;
\t\t}
\t\tif (this.formedYear !== other.formedYear) {
\t\t\treturn false;
\t\t}
\t\tif (this.getMembers().length !== other.getMembers().length) {
\t\t\treturn false;
\t\t}
\t\tfor (const m of this.getMembers()) {
\t\t\tif (!other.containsMember(m)) {
\t\t\t\treturn false;
\t\t\t}
\t\t}
\t\treturn true;
\t}
}"""

TS_SONG_READONLY = """\
// --- Provided read-only: src/items/song.ts ---
export type Genre = "alt" | "hip-hop" | "rap" | "classical" | "rock" | "emo" | "pop" | "electronic";

export class Song {
\tpublic readonly name: string;
\tprivate readonly artists: Artist[];
\tpublic readonly duration: number;
\tprivate readonly genres: Genre[];

\tpublic constructor(n: string, as: Artist[], duration: number, gs: Genre[]) {
\t\tthis.name = n;
\t\tthis.artists = [...as];
\t\tthis.duration = duration;
\t\tthis.genres = [...gs];
\t}

\tpublic getArtists(): Artist[] {
\t\tconst ret: Artist[] = [];
\t\tfor (const a of this.artists) {
\t\t\tret.push(a);
\t\t}
\t\treturn ret;
\t}

\tpublic getGenres(): Genre[] {
\t\tconst ret: Genre[] = [];
\t\tfor (const g of this.genres) {
\t\t\tret.push(g);
\t\t}
\t\treturn ret;
\t}

\tpublic equals(other: Song): boolean {
\t\tif (other.name !== this.name || other.duration !== this.duration) {
\t\t\treturn false;
\t\t}
\t\tif (other.artists.length !== this.artists.length) {
\t\t\treturn false;
\t\t}
\t\tfor (const a of this.getArtists()) {
\t\t\tif (!other.getArtists().some((otherA: Artist) => a.equals(otherA))) {
\t\t\t\treturn false;
\t\t\t}
\t\t}
\t\treturn true;
\t}
}"""

TS_RADIOSTATION_READONLY = """\
// --- Provided read-only: src/items/radiostation.ts ---
import assert from "node:assert";

export type Genre = "alt" | "hip-hop" | "rap" | "classical" | "rock" | "emo" | "pop" | "electronic";

export class RadioStation {
\tpublic readonly name: string;
\tpublic readonly frequency: number;
\tpublic readonly city: string;
\tprivate readonly genres: Genre[];

\tprivate checkFrequency(frequency: number): void {
\t\tassert(frequency >= 87.9 && frequency <= 107.9, "frequency is out of bounds");
\t\tassert((frequency * 10) % 2 === 1, "frequency must have a single odd digit after the zero");
\t}

\tpublic constructor(name: string, frequency: number, city: string, genres: Genre[]) {
\t\tthis.checkFrequency(frequency);
\t\tthis.name = name;
\t\tthis.frequency = frequency;
\t\tthis.city = city;
\t\tthis.genres = genres;
\t}

\tpublic getGenres(): Genre[] {
\t\treturn [...this.genres];
\t}

\tpublic equals(other: RadioStation): boolean {
\t\treturn this.name === other.name && this.frequency === other.frequency;
\t}

\tpublic compare(other: RadioStation): number {
\t\tif (this.frequency < other.frequency) {
\t\t\treturn -1;
\t\t} else if (this.frequency > other.frequency) {
\t\t\treturn 1;
\t\t} else {
\t\t\treturn 0;
\t\t}
\t}
}"""

TS_ALBUM_SOLVED_READONLY = """\
// --- Provided read-only: src/items/album.ts ---
export class Album {
\tpublic readonly name: string;
\tpublic readonly artist: Artist;
\tpublic readonly year: number;
\tprivate readonly songs: Song[] = [];

\tpublic constructor(n: string, a: Artist, y: number) {
\t\tassert(y % 1 === 0, "album release year must be a whole number");
\t\tassert(y >= 1900 && y <= 2026, "album release year must be a valid year from 1900 to now");
\t\tthis.name = n;
\t\tthis.artist = a;
\t\tthis.year = y;
\t}

\tpublic addSong(song: Song): boolean {
\t\tconst hasMainArtist: boolean = song.getArtists().some((a: Artist) => a.equals(this.artist));
\t\tif (!hasMainArtist) {
\t\t\treturn false;
\t\t}
\t\tconst alreadyOnAlbum: boolean = this.songs.some((s: Song) => s.equals(song));
\t\tif (alreadyOnAlbum) {
\t\t\treturn false;
\t\t}
\t\tthis.songs.push(song);
\t\treturn true;
\t}

\tpublic getTrackList(): string[] {
\t\treturn this.songs.map((s: Song) => s.name);
\t}

\tpublic equals(other: Album): boolean {
\t\tif (this.name !== other.name) {
\t\t\treturn false;
\t\t}
\t\tif (this.year !== other.year) {
\t\t\treturn false;
\t\t}
\t\tif (!this.artist.equals(other.artist)) {
\t\t\treturn false;
\t\t}
\t\tif (this.songs.length !== other.songs.length) {
\t\t\treturn false;
\t\t}
\t\tlet idx: number = 0;
\t\tfor (const m of this.songs) {
\t\t\tif (!other.songs[idx].equals(m)) {
\t\t\t\treturn false;
\t\t\t}
\t\t\tidx = idx + 1;
\t\t}
\t\treturn true;
\t}

\tpublic compare(other: Album): number {
\t\tif (this.year < other.year) {
\t\t\treturn -1;
\t\t} else if (this.year > other.year) {
\t\t\treturn 1;
\t\t} else {
\t\t\treturn 0;
\t\t}
\t}
}"""

TS_PLAYLIST_SOLVED_READONLY = """\
// --- Provided read-only: src/items/playlist.ts ---
export class Playlist {
\tpublic readonly name: string;
\tprivate readonly songs: Song[] = [];

\tpublic constructor(name: string) {
\t\tthis.name = name;
\t}

\tpublic addAtIdx(song: Song, index: number): void {
\t\tassert(index >= 0 && index <= this.songs.length && index % 1 === 0, "not a valid index");
\t\tthis.songs.splice(index, 0, song);
\t}

\tpublic removeAtIdx(index: number): void {
\t\tassert(index >= 0 && index <= this.songs.length && index % 1 === 0, "not a valid index");
\t\tthis.songs.splice(index, 1);
\t}

\tpublic getNumberofSongs(): number {
\t\treturn this.songs.length;
\t}

\tpublic getRunTime(): number {
\t\treturn this.songs.reduce((acc: number, s: Song) => s.duration + acc, 0);
\t}

\tpublic getGenreFrequencies(): { genre: Genre; count: number }[] {
\t\tconst counts: Map<Genre, number> = new Map<Genre, number>();
\t\tfor (const song of this.songs) {
\t\t\tfor (const g of song.getGenres()) {
\t\t\t\tcounts.set(g, (counts.get(g) ?? 0) + 1);
\t\t\t}
\t\t}
\t\tconst result: { genre: Genre; count: number }[] = [];
\t\tfor (const [genre, count] of counts.entries()) {
\t\t\tresult.push({ genre, count });
\t\t}
\t\tresult.sort((a: { genre: Genre; count: number }, b: { genre: Genre; count: number }) => {
\t\t\tif (b.count !== a.count) {
\t\t\t\treturn b.count - a.count;
\t\t\t}
\t\t\treturn a.genre.localeCompare(b.genre);
\t\t});
\t\treturn result;
\t}

\tpublic getRuntimeForGenre(genre: Genre): number {
\t\treturn this.songs
\t\t\t.filter((s: Song) => s.getGenres().includes(genre))
\t\t\t.reduce((acc: number, s: Song) => acc + s.duration, 0);
\t}

\tpublic equals(other: Playlist): boolean {
\t\tif (other.name !== this.name) {
\t\t\treturn false;
\t\t}
\t\tif (other.songs.length !== this.songs.length) {
\t\t\treturn false;
\t\t}
\t\tfor (let i = 0; i < this.songs.length; i++) {
\t\t\tif (!this.songs[i].equals(other.songs[i])) {
\t\t\t\treturn false;
\t\t\t}
\t\t}
\t\treturn true;
\t}

\tpublic compare(other: Playlist): number {
\t\tif (this.getRunTime() < other.getRunTime()) {
\t\t\treturn -1;
\t\t} else if (this.getRunTime() > other.getRunTime()) {
\t\t\treturn 1;
\t\t} else {
\t\t\treturn 0;
\t\t}
\t}
}"""

TS_ORDEREDSET_SOLVED = """\
export interface Comparable<T> {
\tequals(other: T): boolean;
\tcompare(other: T): number;
}

export class OrderedSet<T extends Comparable<T>> {
\tprotected readonly members: T[] = [];

\tpublic add(item: T): boolean {
\t\tif (this.members.some((t: T) => t.equals(item))) {
\t\t\treturn false;
\t\t}
\t\tlet indexToAddAt: number = 0;
\t\tfor (const mem of this.members) {
\t\t\tif (mem.compare(item) >= 0) {
\t\t\t\tthis.members.splice(indexToAddAt, 0, item);
\t\t\t\treturn true;
\t\t\t}
\t\t\tindexToAddAt = indexToAddAt + 1;
\t\t}
\t\tthis.members.push(item);
\t\treturn true;
\t}

\tpublic remove(item: T): boolean {
\t\tconst indexToRm: number = this.members.findIndex((m: T) => m.equals(item));
\t\tif (indexToRm === -1) {
\t\t\treturn false;
\t\t} else {
\t\t\tthis.members.splice(indexToRm, 1);
\t\t\treturn true;
\t\t}
\t}
}"""


def _playlist_starter(q1_todo: bool, q2_todo: bool) -> str:
    q1_body = (
        '\t\t// You may find the string method localeCompare useful.\n\t\tthrow new Error("Unimplemented");'
        if q1_todo
        else (
            "\t\tconst counts: Map<Genre, number> = new Map<Genre, number>();\n"
            "\t\tfor (const song of this.songs) {\n"
            "\t\t\tfor (const g of song.getGenres()) {\n"
            "\t\t\t\tcounts.set(g, (counts.get(g) ?? 0) + 1);\n"
            "\t\t\t}\n"
            "\t\t}\n"
            "\t\tconst result: { genre: Genre; count: number }[] = [];\n"
            "\t\tfor (const [genre, count] of counts.entries()) {\n"
            "\t\t\tresult.push({ genre, count });\n"
            "\t\t}\n"
            "\t\tresult.sort((a: { genre: Genre; count: number }, b: { genre: Genre; count: number }) => {\n"
            "\t\t\tif (b.count !== a.count) {\n"
            "\t\t\t\treturn b.count - a.count;\n"
            "\t\t\t}\n"
            "\t\t\treturn a.genre.localeCompare(b.genre);\n"
            "\t\t});\n"
            "\t\treturn result;"
        )
    )
    q2_body = (
        "\t\treturn -1;"
        if q2_todo
        else (
            "\t\treturn this.songs\n"
            "\t\t\t.filter((s: Song) => s.getGenres().includes(genre))\n"
            "\t\t\t.reduce((acc: number, s: Song) => acc + s.duration, 0);"
        )
    )
    return f"""\
{TS_ARTIST_READONLY}

{TS_SONG_READONLY}

// --- Complete in src/items/playlist.ts ---
export class Playlist {{
\tpublic readonly name: string;
\tprivate readonly songs: Song[] = [];

\tpublic constructor(name: string) {{
\t\tthis.name = name;
\t}}

\tpublic addAtIdx(song: Song, index: number): void {{
\t\tassert(index >= 0 && index <= this.songs.length && index % 1 === 0, "not a valid index");
\t\tthis.songs.splice(index, 0, song);
\t}}

\tpublic removeAtIdx(index: number): void {{
\t\tassert(index >= 0 && index <= this.songs.length && index % 1 === 0, "not a valid index");
\t\tthis.songs.splice(index, 1);
\t}}

\tpublic getNumberofSongs(): number {{
\t\treturn this.songs.length;
\t}}

\tpublic getRunTime(): number {{
\t\treturn this.songs.reduce((acc: number, s: Song) => s.duration + acc, 0);
\t}}

\t/**
\t * Returns all the genres that occur in this playlist,
\t * with the number of times each occurs. Each genre will occur
\t * at most once in the output list.
\t *
\t * @returns an array of {{genre: Genre, count: number}}, ordered in decreasing
\t * order by count, then alphabetically by genre.
\t */
\tpublic getGenreFrequencies(): {{ genre: Genre; count: number }}[] {{
{q1_body}
\t}}

\t/**
\t * Returns the runtime for the given genre: i.e., the
\t * total number of seconds of this genre that play if
\t * you play the whole playlist.
\t *
\t * @returns number of seconds of this genre played if
\t * you play the whole playlist
\t */
\tpublic getRuntimeForGenre(genre: Genre): number {{
{q2_body}
\t}}

\tpublic equals(other: Playlist): boolean {{
\t\tif (other.name !== this.name) {{
\t\t\treturn false;
\t\t}}
\t\tif (other.songs.length !== this.songs.length) {{
\t\t\treturn false;
\t\t}}
\t\tfor (let i = 0; i < this.songs.length; i++) {{
\t\t\tif (!this.songs[i].equals(other.songs[i])) {{
\t\t\t\treturn false;
\t\t\t}}
\t\t}}
\t\treturn true;
\t}}

\tpublic compare(other: Playlist): number {{
\t\tif (this.getRunTime() < other.getRunTime()) {{
\t\t\treturn -1;
\t\t}} else if (this.getRunTime() > other.getRunTime()) {{
\t\t\treturn 1;
\t\t}} else {{
\t\t\treturn 0;
\t\t}}
\t}}
}}"""


# ── Subdeck & Card Definitions (5 Question subdecks, 7 cards) ────────────────────

SUBDECKS_DEF: list[dict] = [
    {
        "position": 1,
        "name": "Question 1 — Get Genre Frequencies (15 pts)",
        "thematic_nature": "Question 1: Frequency counting with Map and two-key deterministic sorting (count desc, genre asc).",
        "documentation": "Implement Playlist.getGenreFrequencies() in src/items/playlist.ts and write tests in test/items/playlist.test.ts.",
        "cards": [
            {
                "key": "Q1",
                "position": 1,
                "title": "Q1(a)+(b): Implement & Test Playlist.getGenreFrequencies() (15 pts)",
                "difficulty": "medium",
                "category": "Maps, Frequency Counting & Sorting",
                "priority": 90,
                "tags": ["cpsc210", "mt3pp", "practice-final", "q1", "map", "sorting", "vitest", "code"],
                "locator": "practice-final-starter-workspace/README.md — Question 1 (a)–(b) (15 pts); src/items/playlist.ts; test/items/playlist.test.ts",
                "quote": (
                    "@returns an array of {genre: Genre, count: number}, ordered in decreasing "
                    "order by count, then alphabetically by genre."
                ),
                "textbook_locator": "Software Construction Textbook — Ch 05: Arrays and Iteration (pp. 105, 110–113)",
                "textbook_quote": (
                    "The four most commonly-used operations are map , filter , reduce , and find . "
                    "map transforms every element, filter keeps a subset, find locates one element, "
                    "and reduce summarises the array."
                ),
                "front": """\
# Practice Final — Question 1: Get Genre Frequencies (15 pts)

### Domain Context (`src/items/playlist.ts` & `src/items/song.ts`)
A `Playlist` stores `private readonly songs: Song[] = []`. A song can appear multiple times in a playlist, and each `Song` can have multiple genres returned by `song.getGenres(): Genre[]`.

`Genre` is:
`"alt" | "hip-hop" | "rap" | "classical" | "rock" | "emo" | "pop" | "electronic"`

### Part (a) — Implementation (`src/items/playlist.ts`)
Complete the body of `getGenreFrequencies()`:
```ts
public getGenreFrequencies(): { genre: Genre; count: number }[]
```
- Return all genres that **occur** in this playlist with the number of times each occurs.
- Each occurring genre appears **at most once** in the returned array (do **not** include count-0 genres).
- Order in **decreasing order by `count`**, then **alphabetically by `genre`** (hint: `localeCompare`).

### Part (b) — Unit Tests (`test/items/playlist.test.ts`)
Write tests inside `describe("Q1: getGenreFrequencies", () => { ... })` covering empty playlists, multi-genre songs, repeated songs, decreasing count ordering, and alphabetical tie-breaking.""",
                "starter_code": _playlist_starter(q1_todo=True, q2_todo=True),
                "back": _playlist_starter(q1_todo=False, q2_todo=True),
                "starter_tests": """\
import { Playlist } from "../../src/items/playlist";
import { describe, expect, test } from "vitest";
import { Song } from "../../src/items/song";
import { Artist } from "../../src/items/artist";

const artist: Artist = new Artist("Test Band", 2001, ["a", "b", "c"]);

describe("Q1: getGenreFrequencies", () => {});""",
                "reference_tests": """\
import { Playlist } from "../../src/items/playlist";
import { describe, expect, test } from "vitest";
import { Song } from "../../src/items/song";
import { Artist } from "../../src/items/artist";

const artist: Artist = new Artist("Test Band", 2001, ["a", "b", "c"]);

describe("Q1: getGenreFrequencies", () => {
\ttest("empty playlist returns an empty array", () => {
\t\tconst pl: Playlist = new Playlist("empty");
\t\texpect(pl.getGenreFrequencies()).to.deep.equal([]);
\t});

\ttest("single song with one genre returns count 1", () => {
\t\tconst pl: Playlist = new Playlist("single");
\t\tpl.addAtIdx(new Song("Track 1", [artist], 180, ["rock"]), 0);
\t\texpect(pl.getGenreFrequencies()).to.deep.equal([{ genre: "rock", count: 1 }]);
\t});

\ttest("orders by decreasing count and omits zero-count genres", () => {
\t\tconst pl: Playlist = new Playlist("counts");
\t\tpl.addAtIdx(new Song("A", [artist], 120, ["pop"]), 0);
\t\tpl.addAtIdx(new Song("B", [artist], 140, ["rock", "pop"]), 1);
\t\tpl.addAtIdx(new Song("C", [artist], 160, ["pop", "alt"]), 2);
\t\texpect(pl.getGenreFrequencies()).to.deep.equal([
\t\t\t{ genre: "pop", count: 3 },
\t\t\t{ genre: "alt", count: 1 },
\t\t\t{ genre: "rock", count: 1 },
\t\t]);
\t});

\ttest("breaks equal-count ties alphabetically and counts repeated songs", () => {
\t\tconst pl: Playlist = new Playlist("ties");
\t\tconst shared: Song = new Song("Loop", [artist], 200, ["rock", "alt"]);
\t\tpl.addAtIdx(shared, 0);
\t\tpl.addAtIdx(shared, 1);
\t\tpl.addAtIdx(new Song("Pop 1", [artist], 150, ["pop"]), 2);
\t\tpl.addAtIdx(new Song("Pop 2", [artist], 150, ["pop"]), 3);
\t\tpl.addAtIdx(new Song("Hip", [artist], 150, ["hip-hop"]), 4);
\t\texpect(pl.getGenreFrequencies()).to.deep.equal([
\t\t\t{ genre: "alt", count: 2 },
\t\t\t{ genre: "pop", count: 2 },
\t\t\t{ genre: "rock", count: 2 },
\t\t\t{ genre: "hip-hop", count: 1 },
\t\t]);
\t});
});""",
                "edge_cases": [
                    "Empty playlist returns [] (not entries with count 0).",
                    "Each genre present on a song increments by 1; a song appearing twice in the playlist counts twice.",
                    "Primary sort key is count descending (b.count - a.count).",
                    "Secondary tie-breaker is alphabetical ascending via a.genre.localeCompare(b.genre).",
                ],
                "lesson": {
                    "easy": {
                        "body": """\
> **Core idea.** Count every genre occurrence across all songs in a `Map<Genre, number>`, turn the map entries into `{ genre, count }` objects, and sort first by higher `count` then alphabetically by `genre`.

### Why use a `Map<Genre, number>` instead of pre-populating all 8 genres?
Only genres that actually appear in `this.songs` belong in the result, so starting with an empty `Map` automatically skips every zero-count genre! As you loop through each `song` and each `g` in `song.getGenres()`, look up `(counts.get(g) ?? 0) + 1` to add `1` safely whether `g` is new or already seen:

```ts
const counts: Map<Genre, number> = new Map<Genre, number>();
for (const song of this.songs) {
\tfor (const g of song.getGenres()) {
\t\tcounts.set(g, (counts.get(g) ?? 0) + 1); // counts each song appearance
\t}
}
const result = Array.from(counts.entries(), ([genre, count]) => ({ genre, count }));
```

### How does the two-part `.sort(...)` comparator break ties?
JavaScript's `.sort((a, b) => ...)` puts `a` before `b` when the comparator returns a negative number. Checking `if (b.count !== a.count) return b.count - a.count;` puts larger counts first, and falling through to `return a.genre.localeCompare(b.genre);` sorts equal counts in `A–Z` order (`"alt"` before `"pop"` before `"rock"`).

> **Think it through:** If `b.count - a.count` were replaced with `a.count - b.count`, what order would the output array have?""",
                        "key_points": [
                            "Accumulate counts in `new Map<Genre, number>()` so zero-count genres are naturally omitted.",
                            "Iterate `this.songs` and `song.getGenres()` so repeated songs and multi-genre songs count properly.",
                            "Sort by `b.count - a.count` when counts differ, else `a.genre.localeCompare(b.genre)`.",
                        ],
                    },
                    "medium": {
                        "body": """\
> **Core idea.** `getGenreFrequencies` is a two-stage pipeline—multiset aggregation via `Map<Genre, number>` followed by a lexicographic two-key comparator `(count desc, genre asc)`.

### Why must the comparator return `b.count - a.count` only when `b.count !== a.count`?
Returning `a.genre.localeCompare(b.genre)` strictly when `b.count === a.count` guarantees that the secondary alphabetical key never overrides the primary count key. Writing the primary comparison and tie-breaker inside one comparator avoids multi-pass unstable sorting bugs and preserves each `{ genre, count }` object once per unique occurring genre in the playlist:

```ts
result.sort((a, b) => {
\tif (b.count !== a.count) {
\t\treturn b.count - a.count; // primary key: decreasing count
\t}
\treturn a.genre.localeCompare(b.genre); // secondary key: alphabetical ascending
});
```

### What edge cases should `test/items/playlist.test.ts` cover for Question 1(b)?
A mutation-strong suite verifies five distinct behaviours: an empty playlist returns `[]`; zero-count genres are omitted completely; a single-song playlist works; a multi-genre song (`["rock", "pop"]`) or repeated song (`pl.addAtIdx(shared, 1)`) increments counts for each playlist slot; and multiple genres sharing the exact same count (e.g., `"alt"`, `"pop"`, `"rock"` all at `2`) appear strictly in alphabetical order.

> **Think it through:** If a song was constructed with `["rock", "pop"]` and added twice to a playlist, why should both `"rock"` and `"pop"` have count `2`, and what happens if you deduplicated `this.songs` with `.equals` before counting?""",
                        "key_points": [
                            "Ch 5: transform `Map` entries into `{ genre, count }[]` before sorting.",
                            "Lexicographic comparator checks `b.count !== a.count` before `a.genre.localeCompare(b.genre)`.",
                            "Tests must isolate empty playlist, repeated songs, multi-genre songs, and equal-count ties.",
                        ],
                    },
                    "hard": {
                        "body": """\
> **Core idea.** Separating frequency tabulation (`O(S * G)` in a `Map`) from total-order sorting (`O(K log K)` where `K <= 8`) keeps `getGenreFrequencies` total, deterministic, and independent of `Array.prototype.sort` stability.

### Why is `localeCompare` safer than `<` / `>` or subtraction, and why check `song.getGenres()` instead of private fields?
Inside `Playlist`, `Song.genres` is `private`, so `Playlist` respects `Song`'s abstraction boundary (Chapter 12–13) by calling `song.getGenres()`, which returns a defensive copy of the array. Furthermore, `a.genre.localeCompare(b.genre)` returns a signed number (`-1`, `0`, `1`) that satisfies `.sort()`'s comparator contract cleanly without boolean-to-number mistakes or subtraction producing `NaN` on string keys:

```ts
// Respect Song encapsulation via getGenres(), then sort by total order (count desc, genre asc)
for (const song of this.songs) {
\tfor (const g of song.getGenres()) {
\t\tcounts.set(g, (counts.get(g) ?? 0) + 1); // Map preserves only occurring genres
\t}
}
return [...counts.entries()]
\t.map(([genre, count]) => ({ genre, count }))
\t.sort((a, b) => (b.count !== a.count ? b.count - a.count : a.genre.localeCompare(b.genre)));
```

### Which mutants survive if your Q1(b) tests only use distinct counts?
If every genre in your test fixture has a unique frequency (e.g., `3, 2, 1`), the `localeCompare` branch is never exercised—so a mutant returning `b.genre.localeCompare(a.genre)` or `0` on ties passes untouched! Testing at least three tied genres (such as `alt`, `pop`, `rock` all with count `2`) plus repeated playlist entries kills both tie-breaker and deduplication mutants.

> **Think it through:** Could `Song` ever contain duplicate entries inside `getGenres()`, and how would `Set` vs direct iteration behave if the spec counts occurrences in the playlist?""",
                        "key_points": [
                            "Use `song.getGenres()` to respect `Song`'s private `genres` encapsulation boundary.",
                            "Combine primary numeric order and secondary `localeCompare` into one total comparator.",
                            "Include >= 2 tied genres in Q1(b) tests to kill tie-breaking mutants.",
                        ],
                    },
                },
            }
        ],
    },
    {
        "position": 2,
        "name": "Question 2 — Get Genre Runtime (15 pts)",
        "thematic_nature": "Question 2: Filtering and reducing a Playlist's songs by Genre without mutating state.",
        "documentation": "Implement Playlist.getRuntimeForGenre(genre) in src/items/playlist.ts and write tests in test/items/playlist.test.ts.",
        "cards": [
            {
                "key": "Q2",
                "position": 1,
                "title": "Q2(a)+(b): Implement & Test Playlist.getRuntimeForGenre() (15 pts)",
                "difficulty": "easy",
                "category": "Array Filter & Reduce",
                "priority": 90,
                "tags": ["cpsc210", "mt3pp", "practice-final", "q2", "filter", "reduce", "vitest", "code"],
                "locator": "practice-final-starter-workspace/README.md — Question 2 (a)–(b) (15 pts); src/items/playlist.ts; test/items/playlist.test.ts",
                "quote": "@returns number of seconds of this genre played if you play the whole playlist",
                "textbook_locator": "Software Construction Textbook — Ch 05: Arrays and Iteration (pp. 105, 110–113)",
                "textbook_quote": (
                    "Prefer the named operation whenever the task is exactly a transform (map), "
                    "a selection (filter), a summary (reduce), or a first-match search (find)"
                ),
                "front": """\
# Practice Final — Question 2: Get Genre Runtime (15 pts)

### Domain Context (`src/items/playlist.ts` & `src/items/song.ts`)
Each `Song` has `public readonly duration: number` (in seconds) and `public getGenres(): Genre[]`. A `Playlist` plays its `songs: Song[]` in order (including any repeated songs).

### Part (a) — Implementation (`src/items/playlist.ts`)
Replace the stub `return -1;` in `getRuntimeForGenre(genre: Genre): number`:
```ts
/**
 * Returns the runtime for the given genre: i.e., the
 * total number of seconds of this genre that play if
 * you play the whole playlist.
 */
public getRuntimeForGenre(genre: Genre): number
```

### Part (b) — Unit Tests (`test/items/playlist.test.ts`)
Write tests inside `describe("Q2: getRuntimeForGenre", () => { ... })` checking:
- Empty playlist returns `0` (not `-1`)
- Genre absent from the playlist returns `0`
- Multi-genre songs count their full `duration` once when matching `genre`
- Mixed playlists sum only songs of `genre`, and repeated songs count once per play""",
                "starter_code": _playlist_starter(q1_todo=False, q2_todo=True),
                "back": _playlist_starter(q1_todo=False, q2_todo=False),
                "starter_tests": """\
import { Playlist } from "../../src/items/playlist";
import { describe, expect, test } from "vitest";
import { Song } from "../../src/items/song";
import { Artist } from "../../src/items/artist";

const artist: Artist = new Artist("Test Band", 2001, ["a", "b", "c"]);

describe("Q2: getRuntimeForGenre", () => {});""",
                "reference_tests": """\
import { Playlist } from "../../src/items/playlist";
import { describe, expect, test } from "vitest";
import { Song } from "../../src/items/song";
import { Artist } from "../../src/items/artist";

const artist: Artist = new Artist("Test Band", 2001, ["a", "b", "c"]);

describe("Q2: getRuntimeForGenre", () => {
\ttest("empty playlist returns 0 seconds", () => {
\t\tconst pl: Playlist = new Playlist("empty");
\t\texpect(pl.getRuntimeForGenre("rock")).to.equal(0);
\t});

\ttest("returns 0 when no song has the requested genre", () => {
\t\tconst pl: Playlist = new Playlist("no-match");
\t\tpl.addAtIdx(new Song("A", [artist], 180, ["pop"]), 0);
\t\tpl.addAtIdx(new Song("B", [artist], 200, ["alt"]), 1);
\t\texpect(pl.getRuntimeForGenre("classical")).to.equal(0);
\t});

\ttest("sums durations of matching single- and multi-genre songs only", () => {
\t\tconst pl: Playlist = new Playlist("mixed");
\t\tpl.addAtIdx(new Song("A", [artist], 180, ["rock"]), 0);
\t\tpl.addAtIdx(new Song("B", [artist], 240, ["pop"]), 1);
\t\tpl.addAtIdx(new Song("C", [artist], 120, ["alt", "rock"]), 2);
\t\texpect(pl.getRuntimeForGenre("rock")).to.equal(300);
\t\texpect(pl.getRuntimeForGenre("alt")).to.equal(120);
\t});

\ttest("counts repeated songs in the playlist each time they play", () => {
\t\tconst pl: Playlist = new Playlist("repeat");
\t\tconst s: Song = new Song("Repeat", [artist], 90, ["electronic", "electronic"]);
\t\tpl.addAtIdx(s, 0);
\t\tpl.addAtIdx(s, 1);
\t\texpect(pl.getRuntimeForGenre("electronic")).to.equal(180);
\t});
});""",
                "edge_cases": [
                    "Empty playlist or missing genre returns 0 (starter stub returns -1).",
                    "Use s.getGenres().includes(genre) so a song with duplicate genre entries still contributes duration once per play.",
                    "Repeated songs in this.songs must each contribute s.duration when playing the whole playlist.",
                ],
                "lesson": {
                    "easy": {
                        "body": """\
> **Core idea.** Filter `this.songs` to the songs whose `getGenres()` includes `genre`, then `reduce` their `duration` values starting from `0`.

### Why does `.filter(...).reduce(..., 0)` match `getRunTime()` so cleanly?
`getRunTime()` right above `getRuntimeForGenre` in `Playlist` already uses `this.songs.reduce((acc, s) => s.duration + acc, 0)` to total every song's seconds. Adding `.filter((s: Song) => s.getGenres().includes(genre))` before `.reduce(...)` keeps only the songs matching `genre` and returns `0` automatically whenever no song matches or the playlist is completely empty:

```ts
public getRuntimeForGenre(genre: Genre): number {
\treturn this.songs
\t\t.filter((s: Song) => s.getGenres().includes(genre)) // keep only songs of this genre
\t\t.reduce((acc: number, s: Song) => acc + s.duration, 0); // start sum at 0, never -1
}
```

### What happens if a song has multiple genres like `["alt", "rock"]`?
That song still plays for its full `duration` whenever you play the whole playlist, so both `getRuntimeForGenre("rock")` and `getRuntimeForGenre("alt")` include its full `duration`. Using `.includes(genre)` also prevents double-counting the same song twice if its genre list happened to contain a duplicate tag, while repeated playlist entries still add once per play because `this.songs` is an ordered list of every scheduled playback slot.

> **Think it through:** If `getRuntimeForGenre` used `0` as the initial accumulator in `reduce`, why did the starter code intentionally put `return -1;` as a failing placeholder stub?""",
                        "key_points": [
                            "Chain `.filter((s) => s.getGenres().includes(genre))` and `.reduce((acc, s) => acc + s.duration, 0)`.",
                            "Starting `reduce` at `0` guarantees `0` for empty playlists and absent genres.",
                            "Checking `.includes(genre)` avoids double-counting a song within a single play.",
                        ],
                    },
                    "medium": {
                        "body": """\
> **Core idea.** Following Chapter 5's named-operations rule, `getRuntimeForGenre` is a pure selection-and-summary pipeline (`filter` then `reduce`) over `this.songs`.

### Why prefer `s.getGenres().includes(genre)` over an inner `for..of` loop adding `s.duration`?
An inner `for (const g of s.getGenres())` loop without an early `break` adds `s.duration` *twice* when a song like `new Song("X", [artist], 90, ["electronic", "electronic"])` carries duplicate tags (`180` seconds for one 90-second play!). Treating `s.getGenres().includes(genre)` as a boolean membership predicate per playlist slot guarantees each play adds `s.duration` at most once:

```ts
// Membership check per song slot prevents double-counting duplicate genre tags
return this.songs
\t.filter((s: Song) => s.getGenres().includes(genre))
\t.reduce((acc: number, s: Song) => acc + s.duration, 0); // 0 identity for empty sum
```

### How do Q2(b) tests distinguish `getRuntimeForGenre` from `getRunTime()`?
Testing a playlist that contains only `"rock"` songs lets a buggy mutant returning `this.getRunTime()` pass every check! Mixing non-matching songs (`"pop"`, `"alt"`) alongside matching ones (`"rock"`), testing an empty playlist (`0`), checking an absent genre (`"classical"` returning `0`), and adding the same song twice proves both genre filtering and per-play summation work cleanly across all playlist configurations without relying on `getRunTime()`.

> **Think it through:** Why can the sum of `getRuntimeForGenre(g)` across all 8 `Genre` values exceed `playlist.getRunTime()`, or be strictly less than `playlist.getRunTime()` on the exact same playlist? Take a multi-genre song and an untagged song into account.""",
                        "key_points": [
                            "Ch 5: `filter` + `reduce` directly expresses conditional summation.",
                            "`includes(genre)` guarantees each song play contributes `s.duration` at most once.",
                            "Q2(b) tests must mix matching and non-matching songs so `this.getRunTime()` mutants fail.",
                        ],
                    },
                    "hard": {
                        "body": """\
> **Core idea.** `getRuntimeForGenre` is a homomorphism over playlist concatenation (`filter` followed by monoid sum with identity `0`), so its correctness depends on predicate precision and avoiding inner-loop double counting.

### Which subtle defects can break `getRuntimeForGenre` even when basic tests pass?
First, returning `this.getRunTime()` when any song matches—caught only when matching and non-matching songs coexist in one playlist. Second, summing `s.duration` inside `for (const g of s.getGenres())` without stopping after the first match—caught by a song carrying duplicate genre entries. Third, deduplicating `this.songs` by `equals`—caught by playing the same `Song` twice in a playlist:

```ts
// Single-pass reduce alternative with zero intermediate array allocation:
public getRuntimeForGenre(genre: Genre): number {
\treturn this.songs.reduce(
\t\t(acc: number, s: Song) => (s.getGenres().includes(genre) ? acc + s.duration : acc),
\t\t0, // additive identity ensures empty/absent playlists return 0
\t);
}
```

### How do Q1 and Q2 differ in how `Playlist` interprets repeated songs?
Both Q1 and Q2 treat `this.songs` as an ordered **sequence** rather than a set: playing the playlist from start to finish plays every slot `0 .. songs.length - 1`. Consequently, a repeated `Song` increments genre frequencies once per occurrence in Q1 and contributes `s.duration` once per occurrence in Q2.

> **Think it through:** In TypeScript strict mode, why does `s.getGenres().includes(genre)` type-check cleanly while calling `this.songs[0].genres` fails to compile?""",
                        "key_points": [
                            "`reduce` with `s.getGenres().includes(genre)` achieves `O(n)` time and `O(1)` extra space.",
                            "Playlist treats `songs` as a sequence: repeated songs count once per occurrence.",
                            "Test mixed-genre playlists, absent genres, and repeated songs to kill all mutants.",
                        ],
                    },
                },
            }
        ],
    },
    {
        "position": 3,
        "name": "Question 3 — Add Song to Album (20 pts)",
        "thematic_nature": "Question 3: Maintaining Album invariants with structural equality (Artist.equals and Song.equals).",
        "documentation": "Implement Album.addSong(song) in src/items/album.ts and write mutation-strong tests in test/items/album.test.ts.",
        "cards": [
            {
                "key": "Q3",
                "position": 1,
                "title": "Q3(a)+(b): Implement & Test Album.addSong() (20 pts)",
                "difficulty": "medium",
                "category": "Invariants & Value Equality",
                "priority": 95,
                "tags": ["cpsc210", "mt3pp", "practice-final", "q3", "equality", "invariants", "vitest", "code"],
                "locator": "practice-final-starter-workspace/README.md — Question 3 (a)–(b) (20 pts); src/items/album.ts; test/items/album.test.ts",
                "quote": (
                    "A song cannot be added if its artists do not contain the main artist of the album, "
                    "or if the song already exists on the album."
                ),
                "textbook_locator": "Software Construction Textbook — Ch 13: Implementation Freedom (pp. 266–269)",
                "textbook_quote": (
                    "a === b is false , because === on objects compares identity, asking whether two names "
                    "refer to the same object in memory. These are two objects, so they are not identical. "
                    "But they denote the same abstract value."
                ),
                "front": """\
# Practice Final — Question 3: Add Song to Album (20 pts)

### Domain Context (`src/items/album.ts`, `song.ts`, `artist.ts`)
An `Album` has `public readonly artist: Artist` and `private readonly songs: Song[] = []`.
- `Artist` defines `equals(other: Artist): boolean` (compares `name`, `formedYear`, and member set).
- `Song` defines `getArtists(): Artist[]` and `equals(other: Song): boolean` (compares `name`, `duration`, and `artists`, **ignoring `genres`**).

### Part (a) — Implementation (`src/items/album.ts`)
Complete `addSong(song: Song): boolean`:
- Return `false` (without mutating `songs`) if `song`'s artists do **not** contain the main artist of the album (`this.artist`).
- Return `false` (without mutating `songs`) if `song` already exists on the album.
- Otherwise append `song` and return `true`.

### Part (b) — Unit Tests (`test/items/album.test.ts`)
Write tests inside `describe("Q3: Album", () => { ... })` testing valid additions (including collaborations and distinct equal `Artist` instances), non-album-artist rejections, duplicate rejections (including distinct equal `Song` instances with different genres), and `getTrackList()` order.""",
                "starter_code": f"""\
{TS_ARTIST_READONLY}

{TS_SONG_READONLY}

// --- Complete addSong in src/items/album.ts ---
export class Album {{
\tpublic readonly name: string;
\tpublic readonly artist: Artist;
\tpublic readonly year: number;
\tprivate readonly songs: Song[] = [];

\tpublic constructor(n: string, a: Artist, y: number) {{
\t\tassert(y % 1 === 0, "album release year must be a whole number");
\t\tassert(y >= 1900 && y <= 2026, "album release year must be a valid year from 1900 to now");
\t\tthis.name = n;
\t\tthis.artist = a;
\t\tthis.year = y;
\t}}

\t/**
\t * Tries to add a song to the album. A song cannot be added
\t * if its artists do not contain the main artist of the album,
\t * or if the song already exists on the album.
\t *
\t * @param song song to add
\t * @returns true if song was successfully added, false otherwise
\t */
\tpublic addSong(song: Song): boolean {{
\t\tthrow new Error("Unimplemented");
\t}}

\tpublic getTrackList(): string[] {{
\t\treturn this.songs.map((s: Song) => s.name);
\t}}

\tpublic equals(other: Album): boolean {{
\t\tif (this.name !== other.name) {{
\t\t\treturn false;
\t\t}}
\t\tif (this.year !== other.year) {{
\t\t\treturn false;
\t\t}}
\t\tif (!this.artist.equals(other.artist)) {{
\t\t\treturn false;
\t\t}}
\t\tif (this.songs.length !== other.songs.length) {{
\t\t\treturn false;
\t\t}}
\t\tlet idx: number = 0;
\t\tfor (const m of this.songs) {{
\t\t\tif (!other.songs[idx].equals(m)) {{
\t\t\t\treturn false;
\t\t\t}}
\t\t\tidx = idx + 1;
\t\t}}
\t\treturn true;
\t}}

\tpublic compare(other: Album): number {{
\t\tif (this.year < other.year) {{
\t\t\treturn -1;
\t\t}} else if (this.year > other.year) {{
\t\t\treturn 1;
\t\t}} else {{
\t\t\treturn 0;
\t\t}}
\t}}
}}""",
                "back": f"""\
{TS_ARTIST_READONLY}

{TS_SONG_READONLY}

{TS_ALBUM_SOLVED_READONLY}""",
                "starter_tests": """\
import { describe, expect, test } from "vitest";
import { Album } from "../../src/items/album";
import { Artist } from "../../src/items/artist";
import { Song } from "../../src/items/song";

const artist: Artist = new Artist("Test Band", 2001, ["a", "b", "c"]);

describe("Q3: Album", () => {
\ttest.todo("test addSong");
});""",
                "reference_tests": """\
import { describe, expect, test } from "vitest";
import { Album } from "../../src/items/album";
import { Artist } from "../../src/items/artist";
import { Song } from "../../src/items/song";

const artist: Artist = new Artist("Test Band", 2001, ["a", "b", "c"]);
const otherArtist: Artist = new Artist("Other Band", 2005, ["x", "y"]);

describe("Q3: Album", () => {
\ttest("adds a valid song by the album's main artist and updates tracklist", () => {
\t\tconst album: Album = new Album("Debut", artist, 2022);
\t\tconst song: Song = new Song("Opener", [artist], 180, ["alt"]);
\t\texpect(album.addSong(song)).to.equal(true);
\t\texpect(album.getTrackList()).to.deep.equal(["Opener"]);
\t});

\ttest("accepts a collaboration song using structural Artist equality", () => {
\t\tconst album: Album = new Album("Collabs", artist, 2023);
\t\tconst sameArtistDiffRef: Artist = new Artist("Test Band", 2001, ["c", "b", "a"]);
\t\tconst featSong: Song = new Song("Duet", [otherArtist, sameArtistDiffRef], 210, ["pop"]);
\t\texpect(album.addSong(featSong)).to.equal(true);
\t\texpect(album.getTrackList()).to.deep.equal(["Duet"]);
\t});

\ttest("rejects a song whose artists do not include the album's main artist", () => {
\t\tconst album: Album = new Album("Debut", artist, 2022);
\t\tconst unrelated: Song = new Song("Wrong Artist", [otherArtist], 190, ["rock"]);
\t\texpect(album.addSong(unrelated)).to.equal(false);
\t\texpect(album.getTrackList()).to.deep.equal([]);
\t});

\ttest("rejects duplicate songs by structural Song.equals (even across object refs and genres)", () => {
\t\tconst album: Album = new Album("Debut", artist, 2022);
\t\tconst first: Song = new Song("Echo", [artist], 200, ["rock"]);
\t\tconst sameSongDiffRefAndGenre: Song = new Song("Echo", [artist], 200, ["pop"]);
\t\texpect(album.addSong(first)).to.equal(true);
\t\texpect(album.addSong(first)).to.equal(false);
\t\texpect(album.addSong(sameSongDiffRefAndGenre)).to.equal(false);
\t\texpect(album.getTrackList()).to.deep.equal(["Echo"]);
\t});

\ttest("allows distinct songs with same name but different duration and preserves order", () => {
\t\tconst album: Album = new Album("Editions", artist, 2024);
\t\tconst shortVer: Song = new Song("Outro", [artist], 120, ["alt"]);
\t\tconst extendedVer: Song = new Song("Outro", [artist], 240, ["alt"]);
\t\texpect(album.addSong(shortVer)).to.equal(true);
\t\texpect(album.addSong(extendedVer)).to.equal(true);
\t\texpect(album.getTrackList()).to.deep.equal(["Outro", "Outro"]);
\t});
});""",
                "edge_cases": [
                    "Must use .equals(...)—never === or Array.prototype.includes(...)—for both Artist and Song.",
                    "Collaboration songs are valid as long as at least one artist in song.getArtists() equals this.artist.",
                    "Song.equals compares name, duration, and artists (ignoring genres), so two Song objects with different genres can still be duplicates.",
                    "Rejected calls must return false without modifying this.songs.",
                ],
                "lesson": {
                    "easy": {
                        "body": """\
> **Core idea.** `Album.addSong` enforces two rules using `.equals(...)`—never `===` or `.includes()`—so separate `Artist` or `Song` objects with matching fields are recognized as equal.

### Why does `.includes(this.artist)` fail in `Album.addSong`?
In TypeScript, `.includes()` checks `===` reference identity (whether two variables point to the exact same object in memory), NOT whether they have the same name, year, and members! Using `.some((a: Artist) => a.equals(this.artist))` and `.some((s: Song) => s.equals(song))` checks structural value equality so equal objects created separately still match reliably every time:

```ts
public addSong(song: Song): boolean {
\t// Use .equals() instead of .includes() so distinct equal instances match
\tif (!song.getArtists().some((a: Artist) => a.equals(this.artist))) {
\t\treturn false;
\t}
\tif (this.songs.some((s: Song) => s.equals(song))) {
\t\treturn false;
\t}
\tthis.songs.push(song);
\treturn true;
}
```

### What must `test/items/album.test.ts` check besides the return boolean?
Always assert `album.getTrackList()` in addition to checking the `true` or `false` return value! Asserting `getTrackList()` proves that a valid `addSong` actually appended the song in exact insertion order, and proves that a rejected `addSong` (wrong artist or duplicate song) left the album's existing tracklist completely untouched and free of any duplicate entries.

> **Think it through:** If `first` has genre `["rock"]` and `second` has the same name, artist, and duration with genre `["pop"]`, why must `album.addSong(second)` return `false` even though their genre lists differ?""",
                        "key_points": [
                            "Check `song.getArtists().some((a) => a.equals(this.artist))` before adding.",
                            "Check `this.songs.some((s) => s.equals(song))` to reject duplicates.",
                            "Never use `.includes()` or `===` on `Artist` or `Song` objects.",
                        ],
                    },
                    "medium": {
                        "body": """\
> **Core idea.** Chapter 13 distinguishes *reference identity* (`===`) from *abstract value equality* (`.equals`); `Album.addSong` must delegate to `Artist.equals` and `Song.equals` so representation boundaries stay intact.

### Why must `Album.addSong` call `Artist.equals` and `Song.equals` instead of comparing fields like `s.name === song.name`?
Comparing only `s.name` rejects legitimate distinct songs that happen to share a title (such as a `120`-second radio edit and a `240`-second extended mix), while `.includes(this.artist)` rejects a collaboration song constructed with a freshly instantiated `new Artist("Test Band", 2001, ["c", "b", "a"])` object whose fields match:

```ts
const hasMainArtist: boolean = song.getArtists().some((a: Artist) => a.equals(this.artist));
const alreadyOnAlbum: boolean = this.songs.some((s: Song) => s.equals(song));
if (!hasMainArtist || alreadyOnAlbum) {
\treturn false; // preserve Album invariant: no foreign songs, no duplicate tracks
}
this.songs.push(song);
return true;
```

### How do you design `album.test.ts` to catch `===` and field-shortcut mutants?
Construct a *second* `Artist` object with reordered members `["c", "b", "a"]` for a guest-feature collaboration song, and a *second* `Song` object with identical `(name, artists, duration)` but a different genre (`["pop"]` vs `["rock"]`), alongside a same-name different-duration song (`120` vs `240`) so `getTrackList()` verifies both insertion and rejection cleanly every single time.

> **Think it through:** Why does `Album` only need to check `this.songs` inside `addSong` without copying `song` or checking `this.artist` again inside `getTrackList()` or `equals()`?""",
                        "key_points": [
                            "Ch 13: `.equals()` compares abstract values, whereas `===` / `.includes()` compares memory references.",
                            "`Song.equals` ignores `genres` and checks `(name, duration, artists)`.",
                            "Test fresh `Artist`/`Song` instances and same-title/different-duration songs to kill mutants.",
                        ],
                    },
                    "hard": {
                        "body": """\
> **Core idea.** `Album` maintains a two-part representation invariant—every element of `this.songs` contains `this.artist` and all elements are pairwise distinct under `Song.equals`—by gating every mutation in `addSong`.

### Why is `getTrackList()` able to avoid re-validating artists or deduplicating on read?
Because `songs` is `private readonly` and `addSong` is the sole mutator of `this.songs` (Chapter 4 invariant preservation). Once `addSong` rejects non-main-artist songs via `Artist.equals` and rejects `Song.equals` duplicates before pushing onto `this.songs`, every subsequent call to `getTrackList()` and `Album.equals` can trust the album's representation invariant unconditionally:

```ts
// Only mutator on Album.songs—invariant holds by induction from empty []
public addSong(song: Song): boolean {
\tconst validArtist = song.getArtists().some((a: Artist) => a.equals(this.artist));
\tconst isDuplicate = this.songs.some((s: Song) => s.equals(song));
\tif (!validArtist || isDuplicate) return false;
\tthis.songs.push(song); // invariant preserved
\treturn true;
}
```

### Which two subtle mutants survive if Q3(b) tests reuse the same `artist` and `song` variables everywhere?
Reusing the exact same `const artist` and `const song` references lets a mutant written with `song.getArtists().includes(this.artist)` and `this.songs.includes(song)` pass every single test! Creating fresh `new Artist(...)` and `new Song(...)` instances with distinct genres and reordered member lists is strictly mandatory to kill both reference-equality mutants.

> **Think it through:** If `Album` later added `removeSong(song: Song): boolean`, why would it also need `findIndex((s) => s.equals(song))` instead of `indexOf(song)`?""",
                        "key_points": [
                            "Ch 4: gating `addSong` preserves `Album`'s invariant by induction from `[]`.",
                            "Reusing object references in tests fails to kill `.includes()` reference-equality mutants.",
                            "Asserting `getTrackList()` confirms rejected additions leave `this.songs` unchanged.",
                        ],
                    },
                },
            }
        ],
    },
    {
        "position": 4,
        "name": "Question 4 — Organizers (35 pts)",
        "thematic_nature": "Question 4: Generic bounded OrderedSet<T extends Comparable<T>> abstraction, inheritance, and avoiding field shadowing across AlbumArchive, FavouriteStations, and WorkoutPlaylists.",
        "documentation": "Design Comparable<T> and OrderedSet<T> in src/organization/orderedset.ts, refactor AlbumArchive, and implement FavouriteStations and WorkoutPlaylists (code-only, no student tests).",
        "cards": [
            {
                "key": "Q4a",
                "position": 1,
                "title": "Q4(a): Design OrderedSet<T> & Refactor AlbumArchive (Design + Refactor)",
                "difficulty": "hard",
                "category": "Generics, Interfaces & Inheritance Design",
                "priority": 95,
                "tags": ["cpsc210", "mt3pp", "practice-final", "q4", "q4a", "generics", "inheritance", "code"],
                "locator": "practice-final-starter-workspace/README.md — Question 4(a) (35 pts); src/organization/orderedset.ts; src/organization/albumarchive.ts",
                "quote": (
                    "Design points will be awarded for a correct implementation that avoids unnecessary "
                    "code duplication between AlbumArchive, FavouriteStations and WorkoutPlaylists."
                ),
                "textbook_locator": "Software Construction Textbook — Ch 13 (p. 273) & Ch 15: Extending Behaviour (pp. 292–298)",
                "textbook_quote": (
                    "A class declares its type parameters after the class name, and may declare more than one: "
                    "Inside the class body, T is used wherever a concrete type would go: as a field type, "
                    "a parameter type, or a return type."
                ),
                "front": """\
# Practice Final — Question 4(a): Design `OrderedSet<T>` & Refactor `AlbumArchive` (35 pts total)

### System Context (`src/organization/orderedset.ts` & `albumarchive.ts`)
Three organizers store items in sorted order with duplicate rejection:
1. `AlbumArchive` (ordered by year via `Album.compare`, duplicate check via `Album.equals`)
2. `FavouriteStations` (ordered by FM frequency via `RadioStation.compare` / `equals`)
3. `WorkoutPlaylists` (ordered by runtime via `Playlist.compare` / `equals`)

### Design Constraints
- Modify only the 4 provided classes and 1 interface (`Comparable`, `OrderedSet`, `AlbumArchive`, `FavouriteStations`, `WorkoutPlaylists`) — do **not** add new classes/interfaces.
- Still export `Comparable`, `OrderedSet`, and `AlbumArchive` as type names.
- You can widen visibility (`private` → `protected` → `public`), never narrow `public` to `private`.
- **Do not write tests** for Question 4 (provided read-only `albumarchive.test.ts` checks `add`, `remove`, duplicate rejection, same-year ties, and `getAlbumsBeforeYear`).

### Task Prompt
1. Define `Comparable<T>` (`equals(other: T): boolean`, `compare(other: T): number`) and `OrderedSet<T extends Comparable<T>>` with `protected readonly members: T[] = []`, `add(item: T): boolean`, and `remove(item: T): boolean`.
2. Refactor `AlbumArchive` to `extends OrderedSet<Album>`, removing duplicated `members`, `add`, and `remove` while keeping `getAlbumsBeforeYear(y: number): string[]`.""",
                "starter_code": f"""\
{TS_ARTIST_READONLY}

{TS_SONG_READONLY}

{TS_ALBUM_SOLVED_READONLY}

// --- Complete src/organization/orderedset.ts ---
export interface Comparable {{}}

export class OrderedSet {{}}

// --- Refactor src/organization/albumarchive.ts ---
export class AlbumArchive {{
\tprivate readonly members: Album[] = [];

\tpublic add(item: Album): boolean {{
\t\tif (this.members.some((t: Album) => t.equals(item))) {{
\t\t\treturn false;
\t\t}}
\t\tlet indexToAddAt: number = 0;
\t\tfor (const mem of this.members) {{
\t\t\tif (mem.compare(item) >= 0) {{
\t\t\t\tthis.members.splice(indexToAddAt, 0, item);
\t\t\t\treturn true;
\t\t\t}}
\t\t\tindexToAddAt = indexToAddAt + 1;
\t\t}}
\t\tthis.members.push(item);
\t\treturn true;
\t}}

\tpublic remove(item: Album): boolean {{
\t\tconst indexToRm: number = this.members.findIndex((a: Album) => a.equals(item));
\t\tif (indexToRm === -1) {{
\t\t\treturn false;
\t\t}} else {{
\t\t\tthis.members.splice(indexToRm, 1);
\t\t\treturn true;
\t\t}}
\t}}

\tpublic getAlbumsBeforeYear(y: number): string[] {{
\t\tconst retAlbums: string[] = [];
\t\tfor (const album of this.members) {{
\t\t\tif (album.year < y) {{
\t\t\t\tretAlbums.push(album.name);
\t\t\t}} else {{
\t\t\t\treturn retAlbums;
\t\t\t}}
\t\t}}
\t\treturn retAlbums;
\t}}
}}""",
                "back": f"""\
{TS_ARTIST_READONLY}

{TS_SONG_READONLY}

{TS_ALBUM_SOLVED_READONLY}

// --- Solution: src/organization/orderedset.ts ---
{TS_ORDEREDSET_SOLVED}

// --- Solution: src/organization/albumarchive.ts ---
export class AlbumArchive extends OrderedSet<Album> {{
\t/**
\t * Returns all names of albums in this archive strictly
\t * before the given year.
\t *
\t * @param y year
\t * @returns names of albums released before the year `y`
\t */
\tpublic getAlbumsBeforeYear(y: number): string[] {{
\t\tconst retAlbums: string[] = [];
\t\tfor (const album of this.members) {{
\t\t\tif (album.year < y) {{
\t\t\t\tretAlbums.push(album.name);
\t\t\t}} else {{
\t\t\t\t// since the albums are ordered, we can
\t\t\t\t// return early here.
\t\t\t\treturn retAlbums;
\t\t\t}}
\t\t}}
\t\treturn retAlbums;
\t}}
}}""",
                "edge_cases": [
                    "Must still export Comparable and OrderedSet as type names.",
                    "Use bounded generic OrderedSet<T extends Comparable<T>> so add/remove can call .equals() and .compare().",
                    "Change members from private to protected on OrderedSet and DELETE private readonly members from AlbumArchive to prevent field shadowing.",
                    "Keep mem.compare(item) >= 0 insertion and early return in getAlbumsBeforeYear.",
                ],
                "lesson": {
                    "easy": {
                        "body": """\
> **Core idea.** Put the sorted `members` array, `add`, and `remove` once in a generic `OrderedSet<T extends Comparable<T>>`, then have `AlbumArchive extends OrderedSet<Album>` inherit them with no duplicate `members` field.

### Why does `OrderedSet<T extends Comparable<T>>` need `Comparable<T>`?
Inside `OrderedSet`, `add` and `remove` call `t.equals(item)` and `mem.compare(item)` on every element. Without `<T extends Comparable<T>>`, TypeScript rejects those calls because an unconstrained type parameter `T` could be a `number` or plain object with no `.equals()` method. Declaring `Comparable<T>` guarantees every `T` provides both operations cleanly:

```ts
export interface Comparable<T> {
\tequals(other: T): boolean;
\tcompare(other: T): number;
}
export class OrderedSet<T extends Comparable<T>> {
\tprotected readonly members: T[] = []; // protected lets subclasses read this.members
\t// add(item: T) and remove(item: T) live here once for all 3 organizers
}
```

### Why must you delete `private readonly members: Album[] = []` from `AlbumArchive`?
If `AlbumArchive` keeps its own `members` field, `add(item)` pushes into `OrderedSet`'s base array while `getAlbumsBeforeYear` reads `AlbumArchive`'s *empty* shadowed array and always returns `[]`! Deleting `members` from `AlbumArchive` ensures both `OrderedSet` methods and `getAlbumsBeforeYear` read the exact same `protected readonly members` array inherited directly from `OrderedSet` with zero hidden shadowing bugs.

> **Think it through:** Because `Album` already defines `equals(other: Album)` and `compare(other: Album)`, why doesn't `Album` even need `implements Comparable<Album>` in TypeScript?""",
                        "key_points": [
                            "Bound `OrderedSet<T extends Comparable<T>>` so `add` and `remove` can call `.equals()` and `.compare()`.",
                            "Make `members` `protected readonly members: T[] = []` in `OrderedSet`.",
                            "Delete `private readonly members` from `AlbumArchive` to avoid field shadowing.",
                        ],
                    },
                    "medium": {
                        "body": """\
> **Core idea.** Parametric polymorphism (`OrderedSet<T extends Comparable<T>>`) paired with subtype inheritance (`extends OrderedSet<Album>`) eliminates 100% of `add`/`remove` duplication while preserving compile-time element types across all three organizers.

### Why is `protected readonly members: T[] = []` preferable to `private` with a `protected getMembers()` copy?
`AlbumArchive.getAlbumsBeforeYear`, `FavouriteStations.getStationsInCity`, and `WorkoutPlaylists.getPlaylistsWithRuntime` all iterate over the ordered sequence directly to filter elements or exit early. Making `members` `protected readonly` keeps it hidden from external callers (preserving the sorted-set invariant outside the class hierarchy) while giving subclasses direct read access with zero copy overhead:

```ts
export class AlbumArchive extends OrderedSet<Album> {
\t// Inherits protected readonly members: Album[], add(item), and remove(item)
\tpublic getAlbumsBeforeYear(y: number): string[] {
\t\tconst retAlbums: string[] = [];
\t\tfor (const album of this.members) {
\t\t\tif (album.year < y) retAlbums.push(album.name);
\t\t\telse return retAlbums; // safe only because OrderedSet maintains sorted order
\t\t}
\t\treturn retAlbums;
\t}
}
```

### How does TypeScript's structural typing make `Comparable<T>` work without editing `Album`, `RadioStation`, or `Playlist`?
Since `Album`, `RadioStation`, and `Playlist` are read-only item classes that each already expose `equals(other)` and `compare(other)` with compatible signatures, TypeScript verifies `Album extends Comparable<Album>` structurally at compile time. You gain strict generic type checking inside `OrderedSet` without modifying a single line of code in `src/items/*`.

> **Think it through:** What happens if someone writes `class OrderedSet<T extends Comparable<unknown>>` or uses `any`—why is F-bounded `<T extends Comparable<T>>` strictly tighter?""",
                        "key_points": [
                            "Ch 13 & 15: `OrderedSet<T extends Comparable<T>>` combines generics with inheritance.",
                            "`protected readonly members` hides state from clients while letting subclasses iterate in sorted order.",
                            "Structural typing lets `Album`, `RadioStation`, and `Playlist` satisfy `Comparable<T>` unmodified.",
                        ],
                    },
                    "hard": {
                        "body": """\
> **Core idea.** `OrderedSet<T extends Comparable<T>>` uses F-bounded quantification and structural subtyping to enforce a single representation invariant (`members` sorted by `compare`, unique by `equals`) across heterogeneous item classes.

### Why must `OrderedSet.add` keep `mem.compare(item) >= 0` and `t.equals(item)` decoupled?
In `AlbumArchive`, `RadioStation`, and `Playlist`, `compare(other) === 0` is **coarser** than `equals(other)`: two distinct albums from `2026`, two stations at `97.9 FM`, or two different 9-minute playlists all have `compare === 0` yet `equals === false`! Checking `equals` for membership and `compare` for insertion order ensures ties can coexist and `remove` deletes only the matching element:

```ts
public add(item: T): boolean {
\tif (this.members.some((t: T) => t.equals(item))) return false; // structural uniqueness
\tlet indexToAddAt = 0;
\tfor (const mem of this.members) {
\t\tif (mem.compare(item) >= 0) { // compare===0 ties are allowed when equals is false
\t\t\tthis.members.splice(indexToAddAt, 0, item);
\t\t\treturn true;
\t\t}
\t\tindexToAddAt++;
\t}
\tthis.members.push(item);
\treturn true;
}
```

### Why should `OrderedSet` stay a concrete or `abstract` class with `protected` rather than `public` `members`?
Exposing `public members` breaks encapsulation completely: external callers could call `.push()` or `.splice()` directly to inject unsorted items or duplicate entries, silently invalidating the early-exit assumption inside `getAlbumsBeforeYear` and `getPlaylistsWithRuntime`. Keeping `members` `protected readonly` preserves the invariant at the module boundary while sharing the implementation cleanly.

> **Think it through:** Could `OrderedSet` also satisfy the organizer requirement if `OrderedSet` took `(equals, compare)` comparator functions in its constructor (composition) vs `extends`—and why does `extends OrderedSet<Album>` require zero boilerplate in subclasses?""",
                        "key_points": [
                            "`compare(other) === 0` is coarser than `equals(other)`—never treat `compare === 0` as a duplicate!",
                            "F-bounded `<T extends Comparable<T>>` prevents mixing incompatible `Comparable` types.",
                            "`protected readonly members` enforces sortedness against external callers.",
                        ],
                    },
                },
            },
            {
                "key": "Q4b",
                "position": 2,
                "title": "Q4(b): FavouriteStations Extending OrderedSet<RadioStation>",
                "difficulty": "easy",
                "category": "Generics & Inheritance",
                "priority": 85,
                "tags": ["cpsc210", "mt3pp", "practice-final", "q4", "q4b", "inheritance", "generics", "code"],
                "locator": "practice-final-starter-workspace/README.md — Question 4(b); src/organization/favouritestations.ts",
                "quote": (
                    "Ensure FavouriteStations supports add(item: RadioStation), remove(item: RadioStation), "
                    "with the same logic as add/remove in AlbumArchive, except with Album replaced by RadioStation."
                ),
                "textbook_locator": "Software Construction Textbook — Ch 15: Extending Behaviour (pp. 292–295)",
                "textbook_quote": (
                    "A subtype honours the supertype's contract when it demands no more and guarantees no less... "
                    "A subclass must also preserve any invariant the base maintains."
                ),
                "front": """\
# Practice Final — Question 4(b): `FavouriteStations` (Part of Q4, 35 pts)

### Specification (`src/organization/favouritestations.ts`)
`FavouriteStations` stores `RadioStation` objects ordered by FM frequency (`87.9`–`107.9`):
- Support `add(item: RadioStation): boolean` and `remove(item: RadioStation): boolean` with the **same logic** as `AlbumArchive` (inherited from `OrderedSet<RadioStation>`—zero duplication!).
- Continue supporting `getStationsInCity(loc: string): RadioStation[]`.
- Keep `FavouriteStations` exported by name.

### Provided Read-Only Tests (`test/organization/favouritestations.test.ts`)
*(Do not write tests; these provided tests check behaviour automatically)*:
- Rejects adding an equal station twice; allows adding two distinct stations with the **same frequency** (`97.9`).
- `remove` returns `false` if absent, `true` once if present, and removing one `97.9` station leaves the other `97.9` station intact.
- `getStationsInCity("Vancouver")` returns matching stations and `[]` if none match.""",
                "starter_code": f"""\
{TS_RADIOSTATION_READONLY}

// --- Provided from Question 4(a): src/organization/orderedset.ts ---
{TS_ORDEREDSET_SOLVED}

// --- Complete src/organization/favouritestations.ts ---
export class FavouriteStations {{
\tprivate readonly members: RadioStation[] = [];

\t// TODO: Question 4(b): support add and remove, with the same logic
\t// and signature as in AlbumArchive, except with Album replaced
\t// by RadioStation.

\t/**
\t * Returns all stations in the archive in a given location.
\t *
\t * @param loc location
\t * @returns stations in city `loc`
\t */
\tpublic getStationsInCity(loc: string): RadioStation[] {{
\t\treturn this.members.filter((rs: RadioStation) => rs.city === loc);
\t}}
}}""",
                "back": f"""\
{TS_RADIOSTATION_READONLY}

// --- Provided from Question 4(a): src/organization/orderedset.ts ---
{TS_ORDEREDSET_SOLVED}

// --- Solution: src/organization/favouritestations.ts ---
export class FavouriteStations extends OrderedSet<RadioStation> {{
\t/**
\t * Returns all stations in the archive in a given location.
\t *
\t * @param loc location
\t * @returns stations in city `loc`
\t */
\tpublic getStationsInCity(loc: string): RadioStation[] {{
\t\treturn this.members.filter((rs: RadioStation) => rs.city === loc);
\t}}
}}""",
                "edge_cases": [
                    "Extend OrderedSet<RadioStation> instead of copying add/remove from AlbumArchive.",
                    "Delete private readonly members: RadioStation[] = [] from FavouriteStations so getStationsInCity reads OrderedSet's inherited protected members.",
                    "RadioStation.equals and RadioStation.compare already satisfy Comparable<RadioStation>.",
                ],
                "lesson": {
                    "easy": {
                        "body": """\
> **Core idea.** Replace `FavouriteStations`'s private `members` array with `extends OrderedSet<RadioStation>` so it inherits `add`, `remove`, and `members` automatically while keeping only `getStationsInCity`.

### Why does `FavouriteStations` need so little code after Q4(a)?
`OrderedSet<T>` already implements `add(item: T)` and `remove(item: T)` using `equals` and `compare`, and `RadioStation` already defines both `equals(other: RadioStation)` and `compare(other: RadioStation)`! Extending `OrderedSet<RadioStation>` substitutes `RadioStation` for `T` everywhere in the base class, leaving only the city-filtering query inside `FavouriteStations` with zero duplicated set logic anywhere in your classes:

```ts
export class FavouriteStations extends OrderedSet<RadioStation> {
\t// Do NOT redeclare `members` here—inherit `protected readonly members` from OrderedSet
\tpublic getStationsInCity(loc: string): RadioStation[] {
\t\treturn this.members.filter((rs: RadioStation) => rs.city === loc);
\t}
}
```

### What goes wrong if you forget to delete `private readonly members: RadioStation[] = []`?
If `FavouriteStations` keeps its own `members` field, `add(s1)` inserts `s1` into `OrderedSet`'s inherited array while `getStationsInCity` reads `FavouriteStations`'s separate empty `members` array and always returns `[]`! Removing that shadowed subclass field declaration immediately makes both `add`/`remove` and `getStationsInCity` operate on the exact same inherited array cleanly without runtime surprises.

> **Think it through:** Why can `FavouriteStations` hold both `"Radio Canada Premiere"` (`97.9`, Vancouver) and `"all beatz"` (`97.9`, Seattle) at the exact same time without rejecting the second station on frequency collision when `add` runs on `OrderedSet`?""",
                        "key_points": [
                            "Use `extends OrderedSet<RadioStation>` so `add` and `remove` are inherited with zero duplication.",
                            "Remove `private readonly members` from `FavouriteStations` to avoid shadowing `OrderedSet.members`.",
                            "Keep only `getStationsInCity(loc: string): RadioStation[]` in `FavouriteStations`.",
                        ],
                    },
                    "medium": {
                        "body": """\
> **Core idea.** `FavouriteStations extends OrderedSet<RadioStation>` instantiates `OrderedSet`'s generic contract for `RadioStation`, proving the base design works across unrelated item types without duplicating a single line of set logic.

### How does `FavouriteStations` satisfy both the functional tests and Question 4(a)'s design rubric?
By extending `OrderedSet<RadioStation>` and deleting its local `members` field, `FavouriteStations` inherits `add(item: RadioStation): boolean`, `remove(item: RadioStation): boolean`, and `protected readonly members: RadioStation[]` directly from `OrderedSet`. Note that `getStationsInCity` must scan every item in `this.members` with `.filter(...)` because stations are sorted by `frequency`, not by `city` name:

```ts
export class FavouriteStations extends OrderedSet<RadioStation> {
\t// Ordered by frequency in OrderedSet; city queries therefore scan with .filter()
\tpublic getStationsInCity(loc: string): RadioStation[] {
\t\treturn this.members.filter((rs: RadioStation) => rs.city === loc);
\t}
}
```

### Why does removing one `97.9` station leave another `97.9` station intact?
`OrderedSet.remove` searches with `m.equals(item)` (which checks both `name` and `frequency`), rather than checking `m.compare(item) === 0` (which checks only `frequency`). That distinction guarantees two distinct radio stations sharing the exact same FM frequency in different cities never accidentally erase each other when one of them is removed from the favourite stations set.

> **Think it through:** Could `FavouriteStations` override `getStationsInCity` to return early like `AlbumArchive.getAlbumsBeforeYear`, or why is a full `.filter` scan over `this.members` strictly required for city lookups here?""",
                        "key_points": [
                            "`OrderedSet<RadioStation>` instantiates `T = RadioStation` with zero duplicated methods.",
                            "`getStationsInCity` must scan `this.members` with `.filter` since `members` is sorted by frequency, not city.",
                            "`remove` uses `equals` rather than `compare === 0`, preserving same-frequency stations.",
                        ],
                    },
                    "hard": {
                        "body": """\
> **Core idea.** `FavouriteStations` demonstrates Liskov-safe specialization (Chapter 15): it preserves `OrderedSet<RadioStation>`'s frequency-sorted invariant without re-implementing mutators or shadowing `members`.

### Why does TypeScript accept `extends OrderedSet<RadioStation>` even though `RadioStation` never mentions `Comparable`?
TypeScript verifies interface conformance via **structural subtyping** rather than requiring an explicit nominal `implements` clause on the class! Because `RadioStation` already defines both `equals(other: RadioStation): boolean` and `compare(other: RadioStation): number`, it satisfies `Comparable<RadioStation>` structurally at compile time. Deleting `private readonly members` ensures `this.members` resolves strictly to `OrderedSet<RadioStation>.members`:

```ts
// Structural subtyping check:
// RadioStation has equals(RadioStation): boolean & compare(RadioStation): number
// Therefore RadioStation <: Comparable<RadioStation> automatically.
export class FavouriteStations extends OrderedSet<RadioStation> {
\tpublic getStationsInCity(loc: string): RadioStation[] {
\t\treturn this.members.filter((rs: RadioStation) => rs.city === loc);
\t}
}
```

### What happens if you accidentally leave `private readonly members: RadioStation[] = []` in `FavouriteStations`?
TypeScript permits subclass field redeclaration when visibility or types shadow cleanly, silently splitting runtime state into two separate arrays! `OrderedSet.add` mutates the base property while `getStationsInCity` filters the empty subclass `members` array, causing every single `getStationsInCity` test assertion in `favouritestations.test.ts` to fail by returning `[]`.

> **Think it through:** Look closely at `RadioStation.equals` in `src/items/radiostation.ts`—notice its JSDoc mentions `frequency and city`, while its code checks `this.name === other.name && this.frequency === other.frequency`; why should you NOT touch `radiostation.ts` in this exam?""",
                        "key_points": [
                            "Structural typing satisfies `Comparable<RadioStation>` without modifying `radiostation.ts`.",
                            "Redeclaring `members` on a subclass silently breaks `getStationsInCity` at runtime.",
                            "`FavouriteStations` adds only its city projection without exposing extra mutators.",
                        ],
                    },
                },
            },
            {
                "key": "Q4c",
                "position": 3,
                "title": "Q4(c): WorkoutPlaylists Extending OrderedSet<Playlist>",
                "difficulty": "easy",
                "category": "Generics & Inheritance",
                "priority": 85,
                "tags": ["cpsc210", "mt3pp", "practice-final", "q4", "q4c", "inheritance", "generics", "code"],
                "locator": "practice-final-starter-workspace/README.md — Question 4(c); src/organization/workoutplaylists.ts",
                "quote": (
                    "Ensure WorkoutPlaylists supports add(item: Playlist), remove(item: Playlist), "
                    "with the same logic as add/remove in AlbumArchive, except with Album replaced by Playlist."
                ),
                "textbook_locator": "Software Construction Textbook — Ch 15: Extending Behaviour (pp. 292–295)",
                "textbook_quote": (
                    "a class can extend another, inheriting its behaviour and refining it. "
                    "This allows an instance of the extending class to be used wherever the original is expected."
                ),
                "front": """\
# Practice Final — Question 4(c): `WorkoutPlaylists` (Part of Q4, 35 pts)

### Specification (`src/organization/workoutplaylists.ts`)
`WorkoutPlaylists` stores `Playlist` objects ordered by runtime (`Playlist.compare`):
- Support `add(item: Playlist): boolean` and `remove(item: Playlist): boolean` with the **same logic** as `AlbumArchive` (inherited from `OrderedSet<Playlist>`).
- Continue supporting `getPlaylistsWithRuntime(low: number, hi: number): Playlist[]` (where `low` and `hi` are in **minutes**).
- Keep `WorkoutPlaylists` exported by name.

### Provided Read-Only Tests (`test/organization/workoutplaylists.test.ts`)
*(Do not write tests; these provided tests check behaviour automatically)*:
- Rejects adding an equal playlist twice; allows two distinct playlists with the same runtime.
- `remove` handles missing playlists, valid removal, and double-removal.
- `getPlaylistsWithRuntime(low, hi)` returns playlists inside `[low, hi]` minutes (excluding those under `low` or over `hi`).""",
                "starter_code": f"""\
{TS_ARTIST_READONLY}

{TS_SONG_READONLY}

{TS_PLAYLIST_SOLVED_READONLY}

// --- Provided from Question 4(a): src/organization/orderedset.ts ---
{TS_ORDEREDSET_SOLVED}

// --- Complete src/organization/workoutplaylists.ts ---
export class WorkoutPlaylists {{
\tprivate members: Playlist[] = [];

\t// TODO: Question 4(c): support add and remove, with the same logic
\t// and signature as in AlbumArchive, except with Album replaced
\t// by Playlist.

\t/**
\t * Gets playlists with runtime in between `low` and `hi`,
\t * so users can get playlists that work for their planned
\t * workout. Returns the same playlist objects as exist
\t * in workoutplaylists.
\t *
\t * @param low minimum time for playlist, in minutes
\t * @param hi maximum time for playlist, in minutes
\t * @returns playlists with runtime in between low and hi
\t */
\tpublic getPlaylistsWithRuntime(low: number, hi: number): Playlist[] {{
\t\tassert(hi >= low, "high bound for playlist length must be greater than or equal to low bound");
\t\tconst retList: Playlist[] = [];
\t\tfor (const p of this.members) {{
\t\t\tif (p.getRunTime() / 60 > hi) {{
\t\t\t\treturn retList;
\t\t\t}} else if (p.getRunTime() / 60 >= low) {{
\t\t\t\tretList.push(p);
\t\t\t}}
\t\t}}
\t\treturn retList;
\t}}
}}""",
                "back": f"""\
{TS_ARTIST_READONLY}

{TS_SONG_READONLY}

{TS_PLAYLIST_SOLVED_READONLY}

// --- Provided from Question 4(a): src/organization/orderedset.ts ---
{TS_ORDEREDSET_SOLVED}

// --- Solution: src/organization/workoutplaylists.ts ---
export class WorkoutPlaylists extends OrderedSet<Playlist> {{
\t/**
\t * Gets playlists with runtime in between `low` and `hi`,
\t * so users can get playlists that work for their planned
\t * workout. Returns the same playlist objects as exist
\t * in workoutplaylists.
\t *
\t * @param low minimum time for playlist, in minutes
\t * @param hi maximum time for playlist, in minutes
\t * @returns playlists with runtime in between low and hi
\t */
\tpublic getPlaylistsWithRuntime(low: number, hi: number): Playlist[] {{
\t\tassert(hi >= low, "high bound for playlist length must be greater than or equal to low bound");
\t\tconst retList: Playlist[] = [];
\t\tfor (const p of this.members) {{
\t\t\tif (p.getRunTime() / 60 > hi) {{
\t\t\t\treturn retList;
\t\t\t}} else if (p.getRunTime() / 60 >= low) {{
\t\t\t\tretList.push(p);
\t\t\t}}
\t\t}}
\t\treturn retList;
\t}}
}}""",
                "edge_cases": [
                    "Extend OrderedSet<Playlist> and delete private members: Playlist[] = [] to avoid shadowing OrderedSet.members.",
                    "getPlaylistsWithRuntime depends on OrderedSet keeping members sorted ascending by Playlist.compare (runtime) for its early return when p.getRunTime() / 60 > hi.",
                    "low and hi are in minutes while Playlist.getRunTime() returns seconds.",
                ],
                "lesson": {
                    "easy": {
                        "body": """\
> **Core idea.** Extend `OrderedSet<Playlist>` and remove `private members: Playlist[] = []` so `WorkoutPlaylists` inherits sorted `add` and `remove`, which `getPlaylistsWithRuntime`'s early return depends on.

### Why does `getPlaylistsWithRuntime` rely on `OrderedSet` keeping `members` sorted?
Look at the `if (p.getRunTime() / 60 > hi) return retList;` line inside `getPlaylistsWithRuntime`. It stops looping as soon as it sees a playlist longer than `hi` minutes! If `OrderedSet.add` did not insert playlists in ascending runtime order via `Playlist.compare`, a short playlist placed after a long one would be skipped:

```ts
export class WorkoutPlaylists extends OrderedSet<Playlist> {
\t// Remove `private members: Playlist[] = []` so we read OrderedSet's sorted members
\tpublic getPlaylistsWithRuntime(low: number, hi: number): Playlist[] {
\t\tassert(hi >= low, "high bound for playlist length must be greater than or equal to low bound");
\t\tconst retList: Playlist[] = [];
\t\tfor (const p of this.members) {
\t\t\tif (p.getRunTime() / 60 > hi) return retList; // safe because OrderedSet keeps members sorted
\t\t\telse if (p.getRunTime() / 60 >= low) retList.push(p);
\t\t}
\t\treturn retList;
\t}
}
```

### Why is `diffOrder` allowed in `WorkoutPlaylists` even though it has the same runtime as `pl`?
Two playlists containing the same songs in different order still have the same total runtime (`Playlist.compare` returns `0`), yet `Playlist.equals` compares playlist name and exact song sequence and returns `false`! Because `OrderedSet.add` checks `equals` for duplicates and `compare` only for insertion position, both playlists belong in the set.

> **Think it through:** What unit mismatch bug would happen if `getPlaylistsWithRuntime` checked `p.getRunTime() > hi` without dividing by `60`?""",
                        "key_points": [
                            "Extend `OrderedSet<Playlist>` and delete `private members` from `WorkoutPlaylists`.",
                            "`getPlaylistsWithRuntime`'s early `return retList` requires ascending runtime order from `OrderedSet`.",
                            "`Playlist.getRunTime()` returns seconds, so divide by `60` before comparing against `low`/`hi` minutes.",
                        ],
                    },
                    "medium": {
                        "body": """\
> **Core idea.** `WorkoutPlaylists extends OrderedSet<Playlist>` shares sorted set mechanics with `AlbumArchive` and `FavouriteStations` while exploiting `OrderedSet`'s sorted invariant for early exit in `getPlaylistsWithRuntime`.

### How do all three Question 4 organizers fit into one `OrderedSet<T>` hierarchy?
`AlbumArchive`, `FavouriteStations`, and `WorkoutPlaylists` all extend `OrderedSet<T>` with `T` specialized to `Album`, `RadioStation`, and `Playlist` respectively. None of the three subclasses duplicates `members`, `add`, or `remove`; instead, each inherits the exact same sorted-set operations cleanly and contributes only its own domain-specific query method for external callers to call directly:

```ts
// Shared base: OrderedSet<T extends Comparable<T>>
//  ├── AlbumArchive      extends OrderedSet<Album>        (+ getAlbumsBeforeYear)
//  ├── FavouriteStations extends OrderedSet<RadioStation> (+ getStationsInCity)
//  └── WorkoutPlaylists  extends OrderedSet<Playlist>     (+ getPlaylistsWithRuntime)
```

### Why does `WorkoutPlaylists` keep `getPlaylistsWithRuntime` instead of moving range queries into `OrderedSet`?
Each organizer queries its elements differently: `AlbumArchive` compares `album.year < y`, `FavouriteStations` filters by `rs.city === loc` (an attribute completely unrelated to its FM-frequency sort key!), and `WorkoutPlaylists` converts seconds (`getRunTime() / 60`) into a `[low, hi]` minute window. Keeping domain-specific projections on subclasses keeps `OrderedSet<T>` focused, small, reusable, and cohesive.

> **Think it through:** If a caller mutates a `Playlist` object *after* adding it to `WorkoutPlaylists` (by calling `pl.addAtIdx(...)`), what sorted-order invariant of `OrderedSet` could silently break on subsequent range queries and early returns inside `getPlaylistsWithRuntime`?""",
                        "key_points": [
                            "All three organizers share `OrderedSet<T>` with zero duplicated `add`/`remove` code.",
                            "Domain-specific queries stay on subclasses so `OrderedSet<T>` remains cohesive.",
                            "`WorkoutPlaylists` relies on `OrderedSet` sorting ascending by `Playlist.compare`.",
                        ],
                    },
                    "hard": {
                        "body": """\
> **Core idea.** Inheriting `OrderedSet<Playlist>` couples `WorkoutPlaylists`'s early-exit loop to `OrderedSet`'s ascending sort invariant (`mem.compare(item) >= 0`) and distinguishes `Playlist.equals` from `Playlist.compare === 0`.

### Why does `Playlist.compare` allow two equal-runtime playlists while `OrderedSet.add` rejects identical ones?
`Playlist.compare` induces a total preorder over total runtime (`getRunTime()`), whereas `Playlist.equals` checks both `name` and exact track-by-track equality (`songs[i].equals(other.songs[i])`). In `workoutplaylists.test.ts`, `pl` and `diffOrder` both run `540` seconds (`9` minutes) yet `diffOrder.equals(pl)` is `false`, so `OrderedSet` stores both playlists side by side without treating them as duplicates:

```ts
// Ascending order invariant maintained by OrderedSet.add:
// for all 0 <= i < j < members.length: members[i].compare(members[j]) <= 0
for (const p of this.members) {
\tif (p.getRunTime() / 60 > hi) {
\t\treturn retList; // valid early exit only under non-decreasing runtime invariant
\t} else if (p.getRunTime() / 60 >= low) {
\t\tretList.push(p);
\t}
}
```

### What happens if you forget to remove `private members: Playlist[] = []` in `WorkoutPlaylists`?
TypeScript does not reject redeclaring `private members` on the subclass—yet at runtime `OrderedSet.add` populates the base array while `getPlaylistsWithRuntime` reads `WorkoutPlaylists`'s empty shadowed array and always returns `[]`! Deleting `private members` guarantees both methods always read the exact same inherited `protected readonly members` array from `OrderedSet`.

> **Think it through:** Because `Playlist` is mutable (`addAtIdx` / `removeAtIdx`), why is `OrderedSet<Playlist>` vulnerable to representation exposure if callers retain aliases to added playlists and mutate their runtimes?""",
                        "key_points": [
                            "Early exit in `getPlaylistsWithRuntime` assumes `members[i].compare(members[j]) <= 0`.",
                            "`Playlist.equals` checks name + ordered tracks, whereas `Playlist.compare` checks only runtime.",
                            "Deleting `private members` prevents silent field shadowing.",
                        ],
                    },
                },
            },
        ],
    },
    {
        "position": 5,
        "name": "Question 5 — Load Artists (15 pts)",
        "thematic_nature": "Question 5: Async loading, untrusted JSON runtime type-narrowing via Result, and unit testing with ReadFileLike test doubles.",
        "documentation": "Implement loadArtist() (and rawToArtist()) in src/loading/loadArtist.ts and test with test doubles in test/loading/loadArtist.test.ts.",
        "cards": [
            {
                "key": "Q5",
                "position": 1,
                "title": "Q5(a)+(b): Implement & Test loadArtist() with Test Doubles (15 pts)",
                "difficulty": "medium",
                "category": "Async I/O, Validation & Test Doubles",
                "priority": 95,
                "tags": ["cpsc210", "mt3pp", "practice-final", "q5", "async", "json", "test-doubles", "vitest", "code"],
                "locator": "practice-final-starter-workspace/README.md — Question 5 (a)–(b) (15 pts); src/loading/loadArtist.ts; test/loading/loadArtist.test.ts",
                "quote": (
                    "Throws if the file could not be read or if the value read is not a "
                    "valid ArtistJSON, or if the Artist constructor throws."
                ),
                "textbook_locator": "Software Construction Textbook — Ch 08 (p. 170) & Ch 14: Defining Boundaries (pp. 284–285)",
                "textbook_quote": (
                    "A stand-in like this is called a test double, or a mock object: it satisfies the same "
                    "contract as the real thing but is simpler and observable, so the code under test can be "
                    "exercised in isolation."
                ),
                "front": """\
# Practice Final — Question 5: Load Artists (15 pts)

### Domain Context (`src/loading/loadArtist.ts`)
```ts
type ReadFileLike = (path: string) => Promise<Buffer>;
export type ArtistJSON = { name: string; formedYear: number; members: string[] };
```
`Artist`'s constructor throws an `AssertionError` if `formedYear` is not an integer in `[1900, 2026]`.

### Part (a) — Implementation (`src/loading/loadArtist.ts`)
Implement `loadArtist(filepath: string, read: ReadFileLike): Promise<Artist>` (completing `rawToArtist(raw: unknown): Result<Artist, string>` if helpful):
1. Call `await read(filepath)` and parse UTF-8 text with `JSON.parse`.
2. Validate at runtime that the parsed JSON is a non-null, non-array object matching `ArtistJSON` (`name: string`, `formedYear: number`, `members: string[]` where **every element** is a `string`).
3. Construct and return `new Artist(name, formedYear, members)`.
4. **Reject (throw)** if `read` fails, `JSON.parse` fails, the value is not valid `ArtistJSON`, or `new Artist(...)` throws.

### Part (b) — Unit Tests (`test/loading/loadArtist.test.ts`)
Test `loadArtist` using **in-memory `ReadFileLike` test doubles** (do **not** use `readFile` from `node:fs/promises`):
- Valid `ArtistJSON` returns matching `Artist` (and verify `read` receives `filepath`).
- Rejects on read failure, invalid JSON syntax, non-object JSON (`null`, `[]`, primitives), invalid `ArtistJSON` fields (including non-string elements in `members`), and invalid `formedYear`.""",
                "starter_code": f"""\
{TS_ARTIST_READONLY}

// Equivalent to @ubccpsc/210-toolkit Result<T, E>
export type Result<T, E> = {{ ok: true; value: T }} | {{ ok: false; error: E }};

type ReadFileLike = (path: string) => Promise<Buffer>;

export type ArtistJSON = {{
\tname: string;
\tformedYear: number;
\tmembers: string[];
}};

/**
 * Converts the provided raw object into an Artist if the object
 * contains the fields in ArtistJSON.
 *
 * @param raw an object that might be an artist
 * @returns An ok: false result if the given `raw` cannot
 * be turned into an Artist, and ok: true with the Artist value
 * if it could.
 */
export function rawToArtist(raw: unknown): Result<Artist, string> {{
\tif (typeof raw !== "object" || raw === null || Array.isArray(raw)) {{
\t\treturn {{ ok: false, error: "Not an object" }};
\t}}
\tconst fields: Record<string, unknown> = raw as Record<string, unknown>;
\tconst name: unknown = fields.name;
\tif (typeof name !== "string") {{
\t\treturn {{ ok: false, error: "Name must be present and be a string" }};
\t}}
\t// TODO: complete rawToArtist, if you'd like to use it
\treturn {{ ok: false, error: "unimplemented" }};
}}

/**
 * Loads an artist from the filepath, using the provided `read` function.
 * Throws if the file could not be read or if the value read is not a
 * valid ArtistJSON, or if the Artist constructor throws.
 *
 * @param filepath path to read the artist from
 * @param read function to use to read from `filepath`
 */
export async function loadArtist(filepath: string, read: ReadFileLike): Promise<Artist> {{
\t// You may find JSON.parse and Buffer.toString useful
\tthrow new Error("Unimplemented");
}}""",
                "back": f"""\
{TS_ARTIST_READONLY}

// Equivalent to @ubccpsc/210-toolkit Result<T, E>
export type Result<T, E> = {{ ok: true; value: T }} | {{ ok: false; error: E }};

type ReadFileLike = (path: string) => Promise<Buffer>;

export type ArtistJSON = {{
\tname: string;
\tformedYear: number;
\tmembers: string[];
}};

/**
 * Converts the provided raw object into an Artist if the object
 * contains the fields in ArtistJSON.
 *
 * @param raw an object that might be an artist
 * @returns An ok: false result if the given `raw` cannot
 * be turned into an Artist, and ok: true with the Artist value
 * if it could.
 */
export function rawToArtist(raw: unknown): Result<Artist, string> {{
\tif (typeof raw !== "object" || raw === null || Array.isArray(raw)) {{
\t\treturn {{ ok: false, error: "Not an object" }};
\t}}
\tconst fields: Record<string, unknown> = raw as Record<string, unknown>;
\tconst name: unknown = fields.name;
\tif (typeof name !== "string") {{
\t\treturn {{ ok: false, error: "Name must be present and be a string" }};
\t}}
\tconst formedYear: unknown = fields.formedYear;
\tif (typeof formedYear !== "number") {{
\t\treturn {{ ok: false, error: "formedYear must be present and be a number" }};
\t}}
\tconst members: unknown = fields.members;
\tif (!Array.isArray(members) || !members.every((m: unknown) => typeof m === "string")) {{
\t\treturn {{ ok: false, error: "members must be present and be an array of strings" }};
\t}}
\ttry {{
\t\treturn {{ ok: true, value: new Artist(name, formedYear, members) }};
\t}} catch (err: unknown) {{
\t\tconst msg: string = err instanceof Error ? err.message : String(err);
\t\treturn {{ ok: false, error: msg }};
\t}}
}}

/**
 * Loads an artist from the filepath, using the provided `read` function.
 * Throws if the file could not be read or if the value read is not a
 * valid ArtistJSON, or if the Artist constructor throws.
 *
 * @param filepath path to read the artist from
 * @param read function to use to read from `filepath`
 */
export async function loadArtist(filepath: string, read: ReadFileLike): Promise<Artist> {{
\tconst buf: Buffer = await read(filepath);
\tconst raw: unknown = JSON.parse(buf.toString());
\tconst parsed: Result<Artist, string> = rawToArtist(raw);
\tif (!parsed.ok) {{
\t\tthrow new Error(parsed.error);
\t}}
\treturn parsed.value;
}}""",
                "starter_tests": """\
import { loadArtist, ArtistJSON } from "../../src/loading/loadArtist";
import { Artist } from "../../src/items/artist";
import { describe, expect, test } from "vitest";

const goodArtist: ArtistJSON = {
\tname: "Joe and The Goose",
\tformedYear: 2026,
\tmembers: ["Joe", "Goose"],
};
const goodArtistString: string = JSON.stringify(goodArtist);

const makeBuffer: (s: string) => Buffer = (s: string) => {
\treturn Buffer.from(s);
};

describe("Q5: loadArtist", () => {
\ttest.todo("test loadArtist");
});""",
                "reference_tests": """\
import { loadArtist, ArtistJSON } from "../../src/loading/loadArtist";
import { Artist } from "../../src/items/artist";
import { describe, expect, test } from "vitest";

const goodArtist: ArtistJSON = {
\tname: "Joe and The Goose",
\tformedYear: 2026,
\tmembers: ["Joe", "Goose"],
};
const goodArtistString: string = JSON.stringify(goodArtist);

const makeBuffer: (s: string) => Buffer = (s: string) => {
\treturn Buffer.from(s);
};

describe("Q5: loadArtist", () => {
\ttest("loads a valid ArtistJSON and passes filepath to read", async () => {
\t\tlet requestedPath: string = "";
\t\tconst readStub = async (filepath: string): Promise<Buffer> => {
\t\t\trequestedPath = filepath;
\t\t\treturn makeBuffer(goodArtistString);
\t\t};
\t\tconst artist: Artist = await loadArtist("artists/joe.json", readStub);
\t\texpect(requestedPath).to.equal("artists/joe.json");
\t\texpect(artist.equals(new Artist("Joe and The Goose", 2026, ["Joe", "Goose"]))).to.equal(true);
\t});

\ttest("rejects when read throws an error", async () => {
\t\tconst failingRead = async (): Promise<Buffer> => {
\t\t\tthrow new Error("ENOENT: file not found");
\t\t};
\t\tawait expect(loadArtist("missing.json", failingRead)).rejects.toThrow();
\t});

\ttest("rejects when file content is not valid JSON", async () => {
\t\tconst badJsonRead = async (): Promise<Buffer> => makeBuffer("{not valid json");
\t\tawait expect(loadArtist("bad.json", badJsonRead)).rejects.toThrow();
\t});

\ttest("rejects when parsed JSON is not an object (null, array, primitive)", async () => {
\t\tawait expect(loadArtist("null.json", async () => makeBuffer("null"))).rejects.toThrow();
\t\tawait expect(loadArtist("arr.json", async () => makeBuffer("[]"))).rejects.toThrow();
\t\tawait expect(loadArtist("num.json", async () => makeBuffer("42"))).rejects.toThrow();
\t});

\ttest("rejects when ArtistJSON fields are missing or have wrong types", async () => {
\t\tconst missingName = JSON.stringify({ formedYear: 2020, members: ["Joe"] });
\t\tconst badYearType = JSON.stringify({ name: "Joe", formedYear: "2020", members: ["Joe"] });
\t\tconst nonArrayMembers = JSON.stringify({ name: "Joe", formedYear: 2020, members: "Joe" });
\t\tconst badMemberElem = JSON.stringify({ name: "Joe", formedYear: 2020, members: ["Joe", 42] });

\t\tawait expect(loadArtist("1.json", async () => makeBuffer(missingName))).rejects.toThrow();
\t\tawait expect(loadArtist("2.json", async () => makeBuffer(badYearType))).rejects.toThrow();
\t\tawait expect(loadArtist("3.json", async () => makeBuffer(nonArrayMembers))).rejects.toThrow();
\t\tawait expect(loadArtist("4.json", async () => makeBuffer(badMemberElem))).rejects.toThrow();
\t});

\ttest("rejects when Artist constructor invariants fail (invalid formedYear)", async () => {
\t\tconst tooEarly = JSON.stringify({ name: "Joe", formedYear: 1899, members: ["Joe"] });
\t\tconst tooLate = JSON.stringify({ name: "Joe", formedYear: 2027, members: ["Joe"] });
\t\tconst fractional = JSON.stringify({ name: "Joe", formedYear: 2020.5, members: ["Joe"] });

\t\tawait expect(loadArtist("early.json", async () => makeBuffer(tooEarly))).rejects.toThrow();
\t\tawait expect(loadArtist("late.json", async () => makeBuffer(tooLate))).rejects.toThrow();
\t\tawait expect(loadArtist("frac.json", async () => makeBuffer(fractional))).rejects.toThrow();
\t});
});""",
                "edge_cases": [
                    "Check raw !== null and !Array.isArray(raw) because typeof null === 'object' and typeof [] === 'object'.",
                    "Validate every element of members with Array.isArray(members) && members.every((m) => typeof m === 'string').",
                    "Also guard formedYear with typeof formedYear === 'number' (and Artist constructor checks integer in [1900, 2026]).",
                    "In async Vitest tests, always await expect(loadArtist(...)).rejects.toThrow() and pass an in-memory ReadFileLike double instead of fs/promises.",
                ],
                "lesson": {
                    "easy": {
                        "body": """\
> **Core idea.** `loadArtist` awaits the injected `read` function, parses the `Buffer` with `JSON.parse`, validates every field of `ArtistJSON` at runtime, and throws if anything fails.

### Why isn't `as ArtistJSON` enough after `JSON.parse`?
TypeScript type assertions vanish completely at runtime! Because `JSON.parse` returns untyped data from an external file, a corrupt payload like `{"name":"Joe","members":["a",123]}` slips right past `as ArtistJSON` and breaks later. Checking `typeof`, `Array.isArray`, and `members.every((m) => typeof m === "string")` inside `rawToArtist` catches bad data immediately:

```ts
export async function loadArtist(filepath: string, read: ReadFileLike): Promise<Artist> {
\tconst buf: Buffer = await read(filepath); // throws if read rejects
\tconst raw: unknown = JSON.parse(buf.toString()); // throws on invalid JSON syntax
\tconst parsed: Result<Artist, string> = rawToArtist(raw);
\tif (!parsed.ok) throw new Error(parsed.error); // converts Result failure into thrown error
\treturn parsed.value;
}
```

### How do you test `loadArtist` without touching the real filesystem?
Pass an in-memory `read` arrow function like `async () => makeBuffer(goodArtistString)` for success, or `async () => { throw new Error("ENOENT"); }` for a read failure! Because `loadArtist` is `async` and returns a `Promise`, mark every `test(..., async () => { ... })` as `async` and always `await expect(...).rejects.toThrow()`.

> **Think it through:** If `rawToArtist` checked `Array.isArray(fields.members)` without checking `members.every((m) => typeof m === "string")`, what bad JSON input would sneak past?""",
                        "key_points": [
                            "Validate `name`, `formedYear`, and every element of `members` at runtime—never trust `as ArtistJSON`.",
                            "Await `read(filepath)`, parse `buf.toString()`, and throw `new Error(parsed.error)` when `!parsed.ok`.",
                            "Use `async` tests with in-memory `ReadFileLike` test doubles and `await expect(...).rejects.toThrow()`.",
                        ],
                    },
                    "medium": {
                        "body": """\
> **Core idea.** `loadArtist` combines Chapter 8's boundary validation (`rawToArtist` returning `Result<Artist, string>`) with Chapter 14's dependency injection (`read: ReadFileLike`), enabling fast deterministic tests using stubs and spies.

### Why inject `read: ReadFileLike` instead of calling `readFile` from `node:fs/promises` directly?
Hard-coding `node:fs/promises.readFile` forces every unit test to write temporary files on disk and makes simulating permissions errors or malformed JSON awkward. Injecting `read` lets tests supply a **stub** returning `Buffer.from(...)`, a **failing stub** that rejects, or a **spy** that records `seenPath` to verify `filepath` forwarding:

```ts
// Spy + stub ReadFileLike test double in test/loading/loadArtist.test.ts:
let seenPath = "";
const stubRead = async (p: string): Promise<Buffer> => {
\tseenPath = p; // verifies loadArtist forwards filepath untouched
\treturn makeBuffer(goodArtistString);
};
const artist = await loadArtist("artists/joe.json", stubRead);
expect(seenPath).to.equal("artists/joe.json");
```

### Why must `rawToArtist` catch `new Artist(...)` errors and check `Array.isArray(members)` elements?
`Artist`'s constructor throws an `AssertionError` if `formedYear` is fractional (`2020.5`) or outside `[1900, 2026]`, and an array like `["Joe", 42]` passes `Array.isArray` despite holding a non-string member. Wrapping `new Artist(...)` in `try/catch` fulfills `rawToArtist`'s `Result` contract (`{ ok: false, error }`), which `loadArtist` cleanly converts into a rejected promise on invalid inputs.

> **Think it through:** If a test forgot `await` before `expect(loadArtist(...)).rejects.toThrow()`, why might Vitest pass the test even when `loadArtist` resolved instead of rejecting?""",
                        "key_points": [
                            "Ch 14: injecting `ReadFileLike` decouples `loadArtist` from the filesystem for test-double isolation.",
                            "Ch 8: `rawToArtist` returns `Result` across untrusted JSON and wraps `Artist` invariant assertions.",
                            "Spy on `filepath` in Q5(b) and test `null`, `[]`, bad element types, and bad `formedYear`.",
                        ],
                    },
                    "hard": {
                        "body": """\
> **Core idea.** At the untrusted-data boundary (Chapter 18), `loadArtist` converts external `Buffer` bytes into a validated domain `Artist` via a `Result`-returning parser (`rawToArtist`), while `ReadFileLike` inversion lets tests cover all failure modes in memory.

### Why does `rawToArtist` keep `Result<Artist, string>` while `loadArtist` throws?
Separating pure parsing (`rawToArtist(raw: unknown): Result<Artist, string>`) from async I/O (`loadArtist`) keeps schema validation synchronous, deterministic, and total across untrusted inputs: callers wanting structured error values call `rawToArtist` directly, whereas `loadArtist` translates `{ ok: false, error }` into a rejected `Promise` that satisfies its documented `@throws` contract:

```ts
const formedYear: unknown = fields.formedYear;
const members: unknown = fields.members;
if (typeof formedYear !== "number") return { ok: false, error: "Invalid formedYear" };
// Guard every element: `typeof [] === "object"` and `Array.isArray([1]) === true`
if (!Array.isArray(members) || !members.every((m: unknown) => typeof m === "string")) {
\treturn { ok: false, error: "Invalid members" };
}
```

### Which subtle runtime bugs survive TypeScript strict checks in `loadArtist`?
First, forgetting `typeof formedYear === "number"` (letting `"2026"` slip into `new Artist` where `("2026" as any) % 1 === 0` evaluates to `true` in JS!). Second, checking `Array.isArray(members)` without checking every element is a `string`. Third, omitting `await` on `expect(...).rejects.toThrow()` inside asynchronous tests when verifying failures.

> **Think it through:** Notice in JS that `"2026" >= 1900 && "2026" <= 2026 && "2026" % 1 === 0` evaluates to `true`! Why does `typeof formedYear !== "number"` in `rawToArtist` close that coercion loophole?""",
                        "key_points": [
                            "Without `typeof formedYear === 'number'`, JS coerces `'2026'` to `2026` inside `Artist`'s constructor!",
                            "Separating pure `rawToArtist` (`Result`) from async `loadArtist` (`Promise`) cleanly splits parsing and I/O.",
                            "Always `await` async `.rejects.toThrow()` assertions in Vitest.",
                        ],
                    },
                },
            }
        ],
    },
]


def validate_all_socratic_lessons() -> None:
    """Validate all 7 x 3 = 21 Socratic Parsimony lessons before touching the DB."""
    errors: list[str] = []
    word_counts: dict[str, list[int]] = {t: [] for t in TIERS}

    for subdeck in SUBDECKS_DEF:
        for item in subdeck["cards"]:
            key = item["key"]
            tiers_dict = item["lesson"]
            tier_bodies: list[str] = []
            for tier in TIERS:
                tier_obj = tiers_dict.get(tier)
                errs = validate_lesson_tier(key, tier, tier_obj, require_code_block=True)
                errors.extend(errs)
                if isinstance(tier_obj, dict) and tier_obj.get("body"):
                    b = str(tier_obj["body"]).strip()
                    tier_bodies.append(b)
                    wc = len(b.split())
                    word_counts[tier].append(wc)
                    if wc > LESSON_MAX_WORDS:
                        errors.append(f"{key}[{tier}]: word count {wc} exceeds LESSON_MAX_WORDS={LESSON_MAX_WORDS}")
            if len(tier_bodies) == 3 and len(set(tier_bodies)) < 3:
                errors.append(f"{key}: easy/medium/hard bodies must all be distinct")

    for t in TIERS:
        wc = word_counts[t]
        log.info(f"  Socratic {t:6s}: n={len(wc)}, min={min(wc)}, avg={sum(wc)/len(wc):.1f}, max={max(wc)} words")

    if errors:
        raise ValueError("Socratic Parsimony validation failed:\n" + "\n".join(f" - {e}" for e in errors))
    log.info("Socratic Parsimony validation PASSED: 21/21 lessons conform to all rules.")


def _build_lesson_variants(lesson_dict: dict) -> tuple[str, list[str], dict]:
    variants: dict[str, dict] = {}
    for tier in TIERS:
        variants[tier] = {
            "body": str(lesson_dict[tier]["body"]).strip(),
            "key_points": [str(p).strip() for p in lesson_dict[tier]["key_points"] if str(p).strip()],
            "model_used": "preseeded",
        }
    med = variants["medium"]
    return med["body"], med["key_points"], variants


async def purge_deck_contents(db, deck_id) -> None:
    """Delete all cards, notes, lessons, references, and review logs in deck_id."""
    existing_cards = (await db.scalars(select(Card).where(Card.deck_id == deck_id))).all()
    card_ids = [c.id for c in existing_cards]
    note_ids = list({c.note_id for c in existing_cards})

    if card_ids:
        await db.execute(delete(CardLesson).where(CardLesson.card_id.in_(card_ids)))
        await db.execute(delete(CardReference).where(CardReference.card_id.in_(card_ids)))
        await db.execute(delete(CodeGradeAttempt).where(CodeGradeAttempt.card_id.in_(card_ids)))
        await db.execute(delete(GradingCache).where(GradingCache.card_id.in_(card_ids)))
        await db.execute(delete(TutorSession).where(TutorSession.card_id.in_(card_ids)))
        await db.execute(delete(ReviewLog).where(ReviewLog.card_id.in_(card_ids)))
        await db.execute(delete(Card).where(Card.deck_id == deck_id))

    if note_ids:
        await db.execute(delete(Note).where(Note.id.in_(note_ids)))
    await db.flush()


async def upsert_subdeck_cards(db, user: User, nt, subdeck: Deck, items: list[dict], deck_priority: int) -> list[dict]:
    existing_cards = (
        await db.scalars(select(Card).where(Card.deck_id == subdeck.id).order_by(Card.position))
    ).all()
    by_pos = {c.position: c for c in existing_cards}
    preserve_existing = len(existing_cards) == len(items) and set(by_pos.keys()) == {
        item["position"] for item in items
    }

    summary = []
    if preserve_existing:
        log.info(f"  Preserving {len(items)} existing card(s) in '{subdeck.name}'; updating content & lessons in place.")
        for item in items:
            pos = item["position"]
            card = by_pos[pos]
            note = await db.get(Note, card.note_id)
            med_body, med_kps, variants = _build_lesson_variants(item["lesson"])

            field_values: dict = {
                "Front": item["front"],
                "Back": item["back"],
                "title": item["title"],
                "starter_code": item["starter_code"],
                "language": "typescript",
                "difficulty": item["difficulty"],
                "category": item["category"],
                "edge_cases": item["edge_cases"],
            }
            if "starter_tests" in item:
                field_values["starter_tests"] = item["starter_tests"]
            if "reference_tests" in item:
                field_values["reference_tests"] = item["reference_tests"]

            if note is not None:
                note.field_values = field_values

            doc_parts = [
                f"**Locator**: {item['locator']}",
                f"**Textbook**: {item['textbook_locator']}",
                f'**Key Quote**: "{item["quote"]}"',
                "**Edge Cases**: " + "; ".join(item["edge_cases"]),
            ]
            card.tags = item["tags"]
            card.priority = item["priority"]
            card.documentation = "\n\n".join(doc_parts)
            card.thematic_nature = item["category"]
            card.source_documents = [
                {
                    "name": SOURCE_DOC_TITLE,
                    "locator": item["locator"],
                    "quote": item["quote"],
                    "source_file": SOURCE_ZIP_PATH,
                },
                {
                    "name": TEXTBOOK_SOURCE_TITLE,
                    "locator": item["textbook_locator"],
                    "quote": item["textbook_quote"],
                    "source_file": TEXTBOOK_PDF_PATH,
                },
            ]

            lesson = await db.get(CardLesson, card.id)
            if lesson is None:
                db.add(
                    CardLesson(
                        card_id=card.id,
                        body=med_body,
                        key_points=med_kps,
                        variants=variants,
                        model_used="preseeded",
                        created_at=datetime.now(UTC),
                    )
                )
            else:
                lesson.body = med_body
                lesson.key_points = med_kps
                lesson.variants = variants
                lesson.model_used = "preseeded"

            existing_refs = (
                await db.scalars(
                    select(CardReference)
                    .where(CardReference.card_id == card.id)
                    .order_by(CardReference.position)
                )
            ).all()
            exam_ref = next((r for r in existing_refs if r.source_title == SOURCE_DOC_TITLE), None)
            if exam_ref is None:
                db.add(
                    CardReference(
                        card_id=card.id,
                        quote=item["quote"],
                        quote_verified=True,
                        locator=item["locator"],
                        source_title=SOURCE_DOC_TITLE,
                        position=0,
                    )
                )
            else:
                exam_ref.quote = item["quote"]
                exam_ref.quote_verified = True
                exam_ref.locator = item["locator"]
                exam_ref.position = 0

            tb_ref = next((r for r in existing_refs if r.source_title == TEXTBOOK_SOURCE_TITLE), None)
            if tb_ref is None:
                db.add(
                    CardReference(
                        card_id=card.id,
                        quote=item["textbook_quote"],
                        quote_verified=True,
                        locator=item["textbook_locator"],
                        source_title=TEXTBOOK_SOURCE_TITLE,
                        position=1,
                    )
                )
            else:
                tb_ref.quote = item["textbook_quote"]
                tb_ref.quote_verified = True
                tb_ref.locator = item["textbook_locator"]
                tb_ref.position = 1

            await db.flush()
            summary.append(
                {
                    "key": item["key"],
                    "position": pos,
                    "card_id": str(card.id),
                    "title": item["title"],
                    "mode": "updated_in_place",
                    "dual_axis": "starter_tests" in item,
                }
            )
    else:
        if existing_cards:
            log.info(f"  Found unexpected {len(existing_cards)} card(s) in '{subdeck.name}'; purging and recreating.")
            await purge_deck_contents(db, subdeck.id)

        for item in items:
            pos = item["position"]
            med_body, med_kps, variants = _build_lesson_variants(item["lesson"])
            field_values = {
                "Front": item["front"],
                "Back": item["back"],
                "title": item["title"],
                "starter_code": item["starter_code"],
                "language": "typescript",
                "difficulty": item["difficulty"],
                "category": item["category"],
                "edge_cases": item["edge_cases"],
            }
            if "starter_tests" in item:
                field_values["starter_tests"] = item["starter_tests"]
            if "reference_tests" in item:
                field_values["reference_tests"] = item["reference_tests"]

            note = Note(user_id=user.id, note_type_id=nt.id, field_values=field_values)
            db.add(note)
            await db.flush()

            doc_parts = [
                f"**Locator**: {item['locator']}",
                f"**Textbook**: {item['textbook_locator']}",
                f'**Key Quote**: "{item["quote"]}"',
                "**Edge Cases**: " + "; ".join(item["edge_cases"]),
            ]
            cards = await sync_cards(
                db,
                note,
                nt,
                subdeck.id,
                tags=item["tags"],
                priority=item.get("priority", deck_priority),
                origin="manual",
                documentation="\n\n".join(doc_parts),
                thematic_nature=item["category"],
                source_documents=[
                    {
                        "name": SOURCE_DOC_TITLE,
                        "locator": item["locator"],
                        "quote": item["quote"],
                        "source_file": SOURCE_ZIP_PATH,
                    },
                    {
                        "name": TEXTBOOK_SOURCE_TITLE,
                        "locator": item["textbook_locator"],
                        "quote": item["textbook_quote"],
                        "source_file": TEXTBOOK_PDF_PATH,
                    },
                ],
            )
            card = cards[0]
            card.position = pos
            await db.flush()

            db.add(
                CardReference(
                    card_id=card.id,
                    quote=item["quote"],
                    quote_verified=True,
                    locator=item["locator"],
                    source_title=SOURCE_DOC_TITLE,
                    position=0,
                )
            )
            db.add(
                CardReference(
                    card_id=card.id,
                    quote=item["textbook_quote"],
                    quote_verified=True,
                    locator=item["textbook_locator"],
                    source_title=TEXTBOOK_SOURCE_TITLE,
                    position=1,
                )
            )
            db.add(
                CardLesson(
                    card_id=card.id,
                    body=med_body,
                    key_points=med_kps,
                    variants=variants,
                    model_used="preseeded",
                    created_at=datetime.now(UTC),
                )
            )
            await db.flush()
            summary.append(
                {
                    "key": item["key"],
                    "position": pos,
                    "card_id": str(card.id),
                    "title": item["title"],
                    "mode": "created",
                    "dual_axis": "starter_tests" in item,
                }
            )
            log.info(f"    [{item['key']}] {item['title']} -> {card.id}")

    return summary


async def run_import() -> dict:
    validate_all_socratic_lessons()
    log.info(f"Using DATABASE_URL: {settings.database_url}")

    async with SessionLocal() as db:
        user = await db.scalar(select(User).where(User.email == USER_EMAIL))
        if user is None:
            raise RuntimeError(
                f"User {USER_EMAIL} not found in {settings.database_url}. "
                "Verify backend/.env DATABASE_URL points to the live database."
            )

        cpsc210_deck = await db.scalar(
            select(Deck).where(
                Deck.user_id == user.id,
                Deck.name == ROOT_DECK_NAME,
                Deck.parent_id.is_(None),
            )
        )
        if cpsc210_deck is None:
            raise RuntimeError(f"Root deck '{ROOT_DECK_NAME}' not found for user {USER_EMAIL}")

        log.info(f"Found user {user.email} ({user.id}) and root deck '{cpsc210_deck.name}' ({cpsc210_deck.id})")

        thematic_nature = (
            "CPSC 210 MT3++ Practice Final (Music Organization): frequency maps and multi-key sorting "
            "(Playlist.getGenreFrequencies), filter/reduce aggregation (Playlist.getRuntimeForGenre), "
            "value equality & invariant guarding (Album.addSong), generic bounded OrderedSet<T extends Comparable<T>> "
            "hierarchy (AlbumArchive, FavouriteStations, WorkoutPlaylists), and async JSON validation with "
            "ReadFileLike test doubles (loadArtist)."
        )
        documentation = (
            "Complete 5-question (100 pts) MT3++ Practice Final from practice-final-starter-workspace.zip "
            "organized into 5 Question subdecks under CPSC 210, with 7 code/test cards and 21 3-tier "
            "Socratic Parsimony lessons grounded in Software Construction Textbook.pdf."
        )
        deck_sources = [
            {"name": SOURCE_DOC_TITLE, "path": SOURCE_ZIP_PATH},
            {"name": TEXTBOOK_SOURCE_TITLE, "path": TEXTBOOK_PDF_PATH},
        ]

        practice_final_deck = await db.scalar(
            select(Deck).where(
                Deck.user_id == user.id,
                Deck.parent_id == cpsc210_deck.id,
                Deck.name == DECK_NAME,
            )
        )
        if practice_final_deck is None:
            practice_final_deck = Deck(
                user_id=user.id,
                parent_id=cpsc210_deck.id,
                name=DECK_NAME,
                default_priority=85,
                position=2,
                thematic_nature=thematic_nature,
                documentation=documentation,
                source_documents=deck_sources,
            )
            db.add(practice_final_deck)
            await db.flush()
            log.info(f"+ Created parent deck: '{practice_final_deck.name}' (id={practice_final_deck.id})")
        else:
            practice_final_deck.default_priority = 85
            practice_final_deck.position = 2
            practice_final_deck.thematic_nature = thematic_nature
            practice_final_deck.documentation = documentation
            practice_final_deck.source_documents = deck_sources
            await db.flush()
            log.info(f"= Reusing parent deck: '{practice_final_deck.name}' (id={practice_final_deck.id})")

        # Ensure 0 direct cards on the parent deck so all cards live cleanly in the 5 Question subdecks
        await purge_deck_contents(db, practice_final_deck.id)

        nt = await default_note_type(db, user, "basic", grading_profile="math_code")

        subdeck_summaries = []
        total_cards = 0
        for s_def in SUBDECKS_DEF:
            subdeck = await db.scalar(
                select(Deck).where(
                    Deck.user_id == user.id,
                    Deck.parent_id == practice_final_deck.id,
                    Deck.name == s_def["name"],
                )
            )
            if subdeck is None:
                subdeck = Deck(
                    user_id=user.id,
                    parent_id=practice_final_deck.id,
                    name=s_def["name"],
                    default_priority=85,
                    position=s_def["position"],
                    thematic_nature=s_def["thematic_nature"],
                    documentation=s_def["documentation"],
                    source_documents=deck_sources,
                )
                db.add(subdeck)
                await db.flush()
                log.info(f"+ Created subdeck [{s_def['position']}]: '{subdeck.name}' (id={subdeck.id})")
            else:
                subdeck.default_priority = 85
                subdeck.position = s_def["position"]
                subdeck.thematic_nature = s_def["thematic_nature"]
                subdeck.documentation = s_def["documentation"]
                subdeck.source_documents = deck_sources
                await db.flush()
                log.info(f"= Reusing subdeck [{s_def['position']}]: '{subdeck.name}' (id={subdeck.id})")

            card_summaries = await upsert_subdeck_cards(
                db, user, nt, subdeck, s_def["cards"], deck_priority=85
            )
            total_cards += len(card_summaries)
            subdeck_summaries.append(
                {
                    "subdeck_id": str(subdeck.id),
                    "position": s_def["position"],
                    "name": subdeck.name,
                    "cards": card_summaries,
                }
            )

        await ensure_tree(db, user)
        db.add(
            Import(
                user_id=user.id,
                filename="mt3pp_practice_final_music_organization",
                notes_mapped=total_cards,
                cards_mapped=total_cards,
                warnings=[],
            )
        )
        await db.commit()
        return {
            "root_deck": cpsc210_deck.name,
            "parent_deck_id": str(practice_final_deck.id),
            "parent_deck_name": practice_final_deck.name,
            "subdecks_count": len(subdeck_summaries),
            "total_cards": total_cards,
            "subdecks": subdeck_summaries,
        }


if __name__ == "__main__":
    summary = asyncio.run(run_import())
    print("\n=== IMPORT SUMMARY ===")
    print(json.dumps(summary, indent=2))
