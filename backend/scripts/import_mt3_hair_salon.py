"""Import the CPSC 210 Midterm 3 (Hair Salon Booking and Employees) deck under CPSC 210.

Source:
    C:\\Users\\micha\\OneDrive\\Documents\\UBC BCS ICS\\CPSC 210\\Final  Exam\\MT3 Exam Instructions.pdf

Database note:
    Does NOT override DATABASE_URL; relies on backend/.env via app.db.SessionLocal
    (which points to the live Ars Memoriae database in clever-rutherford).
    Idempotent: purges and recreates only the "Midterm 3 — Hair Salon Booking and Employees"
    deck under "CPSC 210", leaving all other decks (e.g. Lecture Activities) untouched.

Usage:
    backend\\.venv\\Scripts\\python.exe backend\\scripts\\import_mt3_hair_salon.py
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
log = logging.getLogger("import_mt3_hair_salon")

USER_EMAIL = "michael.r.polley@outlook.com"
ROOT_DECK_NAME = "CPSC 210"
DECK_NAME = "Midterm 3 — Hair Salon Booking and Employees"
SOURCE_DOC_TITLE = "MT3 Exam Instructions.pdf (Hair Salon Booking and Employees)"
SOURCE_PDF_PATH = (
    r"C:\Users\micha\OneDrive\Documents\UBC BCS ICS\CPSC 210\Final  Exam\MT3 Exam Instructions.pdf"
)
TEXTBOOK_SOURCE_TITLE = "Software Construction Textbook.pdf"
TEXTBOOK_PDF_PATH = (
    r"C:\Users\micha\OneDrive\Documents\UBC BCS ICS\CPSC 210\01 Textbook\Software Construction Textbook.pdf"
)

# ── Shared TypeScript building blocks (exact code from MT3 Exam Instructions.pdf) ──

TS_SERVICE_READONLY = """\
// --- Provided read-only: src/bookings/service.ts ---
export type Product = string;

/**
 * Class to represent a service offered by the salon. Tracks
 * the time it takes to perform the service, the products used,
 * and whether it wets or dries hair.
 *
 * Note a service can wet and dry hair (e.g., combo service that
 * includes a wash, cut, and blow dry).
 */
export class Service {
\tpublic readonly name: string;
\tpublic readonly wetsHair: boolean;
\tpublic readonly driesHair: boolean;
\tprivate readonly products: Product[];
\tpublic readonly time: number;

\tconstructor(
\t\tn: string,
\t\twetsHair: boolean,
\t\tdriesHair: boolean,
\t\tbaseProducts: Product[],
\t\ttime: number,
\t) {
\t\tthis.name = n;
\t\tthis.wetsHair = wetsHair;
\t\tthis.driesHair = driesHair;
\t\tthis.products = baseProducts;
\t\tthis.time = time;
\t}

\tpublic getProducts(): Product[] {
\t\treturn structuredClone(this.products);
\t}

\tpublic equals(other: Service): boolean {
\t\tif (this.name !== other.name) {
\t\t\treturn false;
\t\t}
\t\tif (this.wetsHair !== other.wetsHair) {
\t\t\treturn false;
\t\t}
\t\tif (this.driesHair !== other.driesHair) {
\t\t\treturn false;
\t\t}
\t\treturn this.time === other.time;
\t}
}"""

TS_APPOINTMENT_BODY = """\
/**
 * A class representing an appointment. Handles time for the appointment
 * and analyses over the services in the appointment.
 */
export class Appointment {
\tprivate readonly customerName: string;
\tprivate readonly customerEmail: string;
\tprivate readonly start: Date;
\tprivate services: Service[];

\tpublic constructor(name: string, email: string, start: Date, services: Service[]) {
\t\tthis.customerName = name;
\t\tthis.customerEmail = email;
\t\tthis.start = start;
\t\tthis.services = services;
\t}

\tpublic overlapsWith(other: Appointment): boolean {
\t\treturn (
\t\t\tthis.getStartTime().getTime() < other.getEndTime().getTime() &&
\t\t\tother.getStartTime().getTime() < this.getEndTime().getTime()
\t\t);
\t}

\tpublic getStartTime(): Date {
\t\treturn new Date(this.start.getTime());
\t}

\tpublic getEndTime(): Date {
\t\tconst apptTimeInMinutes: number = this.services.reduce(
\t\t\t(sumSoFar: number, s: Service) => sumSoFar + s.time,
\t\t\t0,
\t\t);
\t\tconst apptTimeInMs: number = apptTimeInMinutes * 60 * 1000;
\t\treturn new Date(this.start.getTime() + apptTimeInMs);
\t}

\tpublic getServices(): Service[] {
\t\tconst retServices: Service[] = [];
\t\tfor (const s of this.services) {
\t\t\tretServices.push(s);
\t\t}
\t\treturn retServices;
\t}

\t/**
\t * If, from the services in the appointment, hair gets
\t * wet, but there is no service drying hair in the appointment,
\t * suggests a blow dry.
\t *
\t * No suggestions otherwise.
\t *
\t * @returns "blow dry" if this appointment contains a service that
\t * gets hair wet without a service that dries hair. "" if no
\t * service suggested
\t */
\tpublic suggestService(): string {
\t\t// TODO: Complete for Task 1. All tests in test/bookings/service.test.ts should pass.
\t\treturn "TODO";
\t}
}"""

TS_APPOINTMENT_SOLVED_READONLY = """\
// --- Provided read-only: src/bookings/appointment.ts ---
export class Appointment {
\tprivate readonly customerName: string;
\tprivate readonly customerEmail: string;
\tprivate readonly start: Date;
\tprivate services: Service[];

\tpublic constructor(name: string, email: string, start: Date, services: Service[]) {
\t\tthis.customerName = name;
\t\tthis.customerEmail = email;
\t\tthis.start = start;
\t\tthis.services = services;
\t}

\tpublic overlapsWith(other: Appointment): boolean {
\t\treturn (
\t\t\tthis.getStartTime().getTime() < other.getEndTime().getTime() &&
\t\t\tother.getStartTime().getTime() < this.getEndTime().getTime()
\t\t);
\t}

\tpublic getStartTime(): Date {
\t\treturn new Date(this.start.getTime());
\t}

\tpublic getEndTime(): Date {
\t\tconst apptTimeInMinutes: number = this.services.reduce(
\t\t\t(sumSoFar: number, s: Service) => sumSoFar + s.time,
\t\t\t0,
\t\t);
\t\tconst apptTimeInMs: number = apptTimeInMinutes * 60 * 1000;
\t\treturn new Date(this.start.getTime() + apptTimeInMs);
\t}

\tpublic getServices(): Service[] {
\t\treturn [...this.services];
\t}

\tpublic suggestService(): string {
\t\tlet hairGetsWet = false;
\t\tlet hairGetsDried = false;
\t\tfor (const s of this.services) {
\t\t\tif (s.wetsHair) {
\t\t\t\thairGetsWet = true;
\t\t\t}
\t\t\tif (s.driesHair) {
\t\t\t\thairGetsDried = true;
\t\t\t}
\t\t}
\t\treturn hairGetsWet && !hairGetsDried ? "blow dry" : "";
\t}
}"""

TS_EMPLOYEE_BASE = """\
export abstract class Employee {
\tprivate readonly name: string;
\tprivate readonly hourlySalary: number;

\tpublic constructor(n: string, salary: number) {
\t\tthis.name = n;
\t\tthis.hourlySalary = salary;
\t}

\tpublic getPay(hours: number): number {
\t\treturn Math.round(hours * this.hourlySalary * 100) / 100;
\t}

\tpublic getName(): string {
\t\treturn this.name;
\t}
}"""

TS_STYLIST_EXTENDS_EMPLOYEE = """\
export class Stylist extends Employee {
\tprivate appointments: Appointment[] = [];

\tpublic constructor(n: string, salary: number) {
\t\tsuper(n, salary);
\t}

\tpublic addAppointment(newAppointment: Appointment): boolean {
\t\tfor (const b of this.appointments) {
\t\t\tif (b.overlapsWith(newAppointment)) {
\t\t\t\treturn false;
\t\t\t}
\t\t}
\t\tthis.appointments.push(newAppointment);
\t\tthis.appointments.sort((a: Appointment, b: Appointment) => a.getStartTime().getTime() - b.getStartTime().getTime());
\t\treturn true;
\t}

\tpublic completeNextAppointment(): number {
\t\tconst completed: Appointment | undefined = this.appointments.shift();
\t\tif (completed === undefined) {
\t\t\treturn 0;
\t\t}
\t\tconst msWorked: number = completed.getEndTime().getTime() - completed.getStartTime().getTime();
\t\tconst minutesWorked: number = Math.round(msWorked / 60000);
\t\treturn minutesWorked;
\t}
}"""

# ── Card Definitions (7 tasks in exact exam order) ─────────────────────────────────

CARDS: list[dict] = [
    # 1. Task 1: Appointment.suggestService() (20 pts)
    {
        "position": 1,
        "title": "Task 1: Appointment.suggestService() (20 pts)",
        "difficulty": "easy",
        "category": "Arrays & Iteration",
        "priority": 90,
        "tags": ["cpsc210", "mt3", "midterm3", "task1", "arrays", "classes", "code"],
        "locator": "MT3 Exam Instructions.pdf — Task 1 (pp. 1–2, 5–7, 20–21)",
        "quote": (
            '@returns "blow dry" if this appointment contains a service that '
            'gets hair wet without a service that dries hair. "" if no service suggested'
        ),
        "front": """\
# Midterm 3 — Task 1: Implement Service Suggestion (20 pts)

### Domain Context (`src/bookings/service.ts` & `src/bookings/appointment.ts`)
Clients to the hair salon book several services (e.g. `"barber cut only"`, `"wash"`, `"highlights"`, `"long cut wash and dry"`) in one `Appointment`.

`Service` exposes public fields and methods:
- `public readonly name: string`
- `public readonly wetsHair: boolean`
- `public readonly driesHair: boolean`
- `public readonly time: number`
- `public getProducts(): Product[]`

An `Appointment` stores `private services: Service[]`.

### Task Prompt
In `src/bookings/appointment.ts`, complete the body of `suggestService(): string`:
- If, from the services in the appointment, hair gets wet (`wetsHair === true`), **and** there is **no** service drying hair (`driesHair === true`) in the appointment, return `"blow dry"`.
- Return `""` otherwise.

### Provided Read-Only Tests (`test/bookings/service.test.ts`)
*(All 6 tests must pass; you do not need to add additional tests on this task.)*
1. `[barberCut]` (`wetsHair: false, driesHair: false`) → `""`
2. `[wash]` (`wetsHair: true, driesHair: false`) → `"blow dry"`
3. `[cutCombo]` (`wetsHair: true, driesHair: true`) → `""`
4. `[wash, cut, highlights, dry]` (multiple washes, one dry) → `""`
5. `[wash, cut, highlights]` (multiple washes, no dry) → `"blow dry"`
6. `[dry, cut, highlights]` (drying service appears *before* wetting service) → `""`""",
        "starter_code": f"{TS_SERVICE_READONLY}\n\n// --- Complete suggestService() in src/bookings/appointment.ts ---\n{TS_APPOINTMENT_BODY}",
        "back": f"""\
{TS_SERVICE_READONLY}

// --- Solution: src/bookings/appointment.ts ---
export class Appointment {{
\tprivate readonly customerName: string;
\tprivate readonly customerEmail: string;
\tprivate readonly start: Date;
\tprivate services: Service[];

\tpublic constructor(name: string, email: string, start: Date, services: Service[]) {{
\t\tthis.customerName = name;
\t\tthis.customerEmail = email;
\t\tthis.start = start;
\t\tthis.services = services;
\t}}

\tpublic overlapsWith(other: Appointment): boolean {{
\t\treturn (
\t\t\tthis.getStartTime().getTime() < other.getEndTime().getTime() &&
\t\t\tother.getStartTime().getTime() < this.getEndTime().getTime()
\t\t);
\t}}

\tpublic getStartTime(): Date {{
\t\treturn new Date(this.start.getTime());
\t}}

\tpublic getEndTime(): Date {{
\t\tconst apptTimeInMinutes: number = this.services.reduce(
\t\t\t(sumSoFar: number, s: Service) => sumSoFar + s.time,
\t\t\t0,
\t\t);
\t\tconst apptTimeInMs: number = apptTimeInMinutes * 60 * 1000;
\t\treturn new Date(this.start.getTime() + apptTimeInMs);
\t}}

\tpublic getServices(): Service[] {{
\t\tconst retServices: Service[] = [];
\t\tfor (const s of this.services) {{
\t\t\tretServices.push(s);
\t\t}}
\t\treturn retServices;
\t}}

\tpublic suggestService(): string {{
\t\tlet hairGetsWet = false;
\t\tlet hairGetsDried = false;
\t\tfor (const s of this.services) {{
\t\t\tif (s.wetsHair) {{
\t\t\t\thairGetsWet = true;
\t\t\t}}
\t\t\tif (s.driesHair) {{
\t\t\t\thairGetsDried = true;
\t\t\t}}
\t\t}}
\t\tif (hairGetsWet && !hairGetsDried) {{
\t\t\treturn "blow dry";
\t\t}}
\t\treturn "";
\t}}
}}""",
        "edge_cases": [
            "A single combo service with both wetsHair: true and driesHair: true must return \"\".",
            "Order of services does not matter: [dry, cut, highlights] must return \"\".",
            "Multiple wetting services plus one drying service only need one dry -> \"\".",
            "Empty services list or services with wetsHair: false -> \"\".",
        ],
        "lesson_body": """\
> **Core idea.** Track two independent existential flags across the entire `services` list (`hairGetsWet` and `hairGetsDried`) before deciding—never return early when you first see a wet service.

### Why does a naive single-pass early return fail?
Imagine returning `"blow dry"` as soon as you see `s.wetsHair === true`. On `[wash, dry]`, you'd suggest `"blow dry"` before even reaching `dry`! Conversely, on `[dry, cut, highlights]`, `dry` appears *before* `highlights`. Because **any** drying service anywhere in the appointment satisfies **all** wetting services, the predicate is:

`(\\exists s in services : s.wetsHair) && !(\\exists s in services : s.driesHair)`

Checking `some` / two boolean flags over the full list handles combo services (`wetsHair && driesHair` on the same `Service`), arbitrary service ordering, and multiple washes cleanly in one pass.""",
        "lesson_key_points": [
            "Compute both existential conditions (`anyWet` and `anyDry`) over all services before returning.",
            "A combo service (`wetsHair: true, driesHair: true`) sets both flags, yielding `\"\"`.",
            "Service order is irrelevant (`[dry, cut, highlights]` -> `\"\"`).",
        ],
    },

    # 2. Task 2: Test the Salon (30 pts) — pure test-authoring card
    {
        "position": 2,
        "title": "Task 2: Test Salon.addAppointment() (30 pts)",
        "difficulty": "medium",
        "category": "Validating Behaviour & Testing",
        "priority": 90,
        "tags": ["cpsc210", "mt3", "midterm3", "task2", "vitest", "testing", "mutation-testing", "code"],
        "locator": "MT3 Exam Instructions.pdf — Task 2 (pp. 2–3, 8–13, 18–20)",
        "quote": (
            "You will be graded on test strength: tests should build the described scenario, "
            "and contain expect()s to check that the described behaviour is correctly implemented. "
            "If you want to use to.throw(), use it without an argument, as in the sample test."
        ),
        "front": """\
# Midterm 3 — Task 2: Test the Salon (30 pts)

### System Under Test (`src/bookings/salon.ts`, `service.ts`, `appointment.ts`, `stylist.ts`)
- **`Salon(legalProducts, legalServices, openTime, closeTime)`**:
  - Test suite `salon` opens at `10 * 60` (`10:00`) and closes at `19 * 60` (`19:00`).
  - `checkAppointmentTime(appt)` **throws** if `appointmentStart` or `appointmentEnd` (in minutes from midnight) is `< openTime` or `> closeTime`.
  - `checkService(service)` **throws** if no offered service satisfies `s.equals(service)`.
  - `checkProduct(product)` **throws** if `product` is not in `usableProducts`.
  - `addAppointment(appointment, stylist): boolean` calls `checkAppointment(appointment)` (throws if invalid), then delegates to `stylist.addAppointment(appointment)` (returns `false` on overlap, `true` if booked).
- **Crucial detail in `Service.equals(other)`**:
  - Compares **only** `name`, `wetsHair`, `driesHair`, and `time` — it **ignores `products`**.
- **Crucial detail in `Appointment.overlapsWith(other)`**:
  - Uses strict `<` (`this.start < other.end && other.start < this.end`), so back-to-back appointments with zero gap (`10:00–10:30` and `10:30–10:45`) do **not** overlap.

### Task Prompt
In the **Tests** editor (`test/bookings/salon.test.ts`), replace the 4 `test.todo(...)` entries with complete tests:
1. `"can't add a appointment outside business hours"`
2. `"can add two non-conflicting appointments to a stylist"`
3. `"can't add a conflicting appointment to a stylist"`
4. `"can't add a appointment with an offered service that has an unsupported product in its products"`

### Grading Rules
- Graded on **test strength** (mutation testing); tests without `expect()` receive 0 points.
- Whenever using `.to.throw()`, call it **without an argument** (as in the sample test).""",
        "starter_code": "",
        "back": (
            "// Implementation (src/bookings/salon.ts, appointment.ts, service.ts, stylist.ts) is provided unmodified.\n"
            "// See the Tests Solution tab for the completed unit tests for this task."
        ),
        "starter_tests": """\
import { describe, expect, beforeEach, test } from "vitest";

import { Salon } from "../../src/bookings/salon";
import { type Product, Service } from "../../src/bookings/service";
import { Stylist } from "../../src/employees/stylist";
import { Appointment } from "../../src/bookings/appointment";

// legal products
const products: Product[] = ["shampoo", "conditioner", "heat protectant", "bleach", "toner", "dye"];

// legal services
const barberCut: Service = new Service("barber cut only", false, false, [], 15);
const cut: Service = new Service("long cut only", false, false, [], 30);
const wash: Service = new Service("wash", true, false, ["shampoo", "conditioner"], 15);
const dry: Service = new Service("dry", false, true, ["heat protectant"], 20);
const highlights: Service = new Service("highlights", true, false, ["bleach", "toner", "shampoo", "conditioner"], 120);
const dye: Service = new Service("all over dye", true, false, ["dye", "shampoo", "conditioner"], 70);
// list of legal services
const services: Service[] = [barberCut, cut, wash, dry, highlights, dye];

// salon that opens at 10:00 and closes at 19:00, with products/services above
const salon: Salon = new Salon(products, services, 10 * 60, 19 * 60);
// declare the name so tests can use this stylist
let alex: Stylist;

// create a new stylist before each test
beforeEach(() => {
\talex = new Stylist("Alex", 35);
});

describe("Salon: addAppointment", () => {
\ttest("can't add a appointment containing any unsupported service", () => {
\t\tconst badService: Service = new Service("wash and head masssage", true, false, ["shampoo", "conditioner"], 50);
\t\t// a appointment for kim at 12:30 on 2026-11-26
\t\tconst a: Appointment = new Appointment("kim", "kim@canada.ca", new Date(2026, 11, 26, 12, 30), [cut, badService]);
\t\texpect(() => salon.addAppointment(a, alex)).to.throw();
\t});

\ttest.todo("can't add a appointment outside business hours");

\ttest.todo("can add two non-conflicting appointments to a stylist");

\ttest.todo("can't add a conflicting appointment to a stylist");

\ttest.todo("can't add a appointment with an offered service that has an unsupported product in its products");
});""",
        "reference_tests": """\
import { describe, expect, beforeEach, test } from "vitest";

import { Salon } from "../../src/bookings/salon";
import { type Product, Service } from "../../src/bookings/service";
import { Stylist } from "../../src/employees/stylist";
import { Appointment } from "../../src/bookings/appointment";

// legal products
const products: Product[] = ["shampoo", "conditioner", "heat protectant", "bleach", "toner", "dye"];

// legal services
const barberCut: Service = new Service("barber cut only", false, false, [], 15);
const cut: Service = new Service("long cut only", false, false, [], 30);
const wash: Service = new Service("wash", true, false, ["shampoo", "conditioner"], 15);
const dry: Service = new Service("dry", false, true, ["heat protectant"], 20);
const highlights: Service = new Service("highlights", true, false, ["bleach", "toner", "shampoo", "conditioner"], 120);
const dye: Service = new Service("all over dye", true, false, ["dye", "shampoo", "conditioner"], 70);
// list of legal services
const services: Service[] = [barberCut, cut, wash, dry, highlights, dye];

// salon that opens at 10:00 and closes at 19:00, with products/services above
const salon: Salon = new Salon(products, services, 10 * 60, 19 * 60);
// declare the name so tests can use this stylist
let alex: Stylist;

// create a new stylist before each test
beforeEach(() => {
\talex = new Stylist("Alex", 35);
});

describe("Salon: addAppointment", () => {
\ttest("can't add a appointment containing any unsupported service", () => {
\t\tconst badService: Service = new Service("wash and head masssage", true, false, ["shampoo", "conditioner"], 50);
\t\t// a appointment for kim at 12:30 on 2026-11-26
\t\tconst a: Appointment = new Appointment("kim", "kim@canada.ca", new Date(2026, 11, 26, 12, 30), [cut, badService]);
\t\texpect(() => salon.addAppointment(a, alex)).to.throw();
\t});

\ttest("can't add a appointment outside business hours", () => {
\t\t// Starts before 10:00 opening
\t\tconst tooEarly: Appointment = new Appointment("kim", "kim@canada.ca", new Date(2026, 11, 26, 9, 30), [cut]);
\t\texpect(() => salon.addAppointment(tooEarly, alex)).to.throw();

\t\t// Starts inside business hours (18:45) but 30-min cut ends at 19:15 (after 19:00 close)
\t\tconst runsPastClose: Appointment = new Appointment("mira", "mira@canada.ca", new Date(2026, 11, 26, 18, 45), [cut]);
\t\texpect(() => salon.addAppointment(runsPastClose, alex)).to.throw();

\t\t// Starts after 19:00 closing
\t\tconst afterClose: Appointment = new Appointment("joe", "joe@canada.ca", new Date(2026, 11, 26, 19, 30), [barberCut]);
\t\texpect(() => salon.addAppointment(afterClose, alex)).to.throw();
\t});

\ttest("can add two non-conflicting appointments to a stylist", () => {
\t\t// Back-to-back appointments at opening: 10:00-10:30 and 10:30-10:45
\t\tconst a1: Appointment = new Appointment("kim", "kim@canada.ca", new Date(2026, 11, 26, 10, 0), [cut]);
\t\tconst a2: Appointment = new Appointment("mira", "mira@canada.ca", new Date(2026, 11, 26, 10, 30), [wash]);
\t\texpect(salon.addAppointment(a1, alex)).to.equal(true);
\t\texpect(salon.addAppointment(a2, alex)).to.equal(true);
\t});

\ttest("can't add a conflicting appointment to a stylist", () => {
\t\tconst a1: Appointment = new Appointment("kim", "kim@canada.ca", new Date(2026, 11, 26, 12, 0), [cut]);
\t\tconst overlapsEnd: Appointment = new Appointment("mira", "mira@canada.ca", new Date(2026, 11, 26, 12, 15), [wash]);
\t\tconst overlapsStart: Appointment = new Appointment("joe", "joe@canada.ca", new Date(2026, 11, 26, 11, 50), [cut]);

\t\texpect(salon.addAppointment(a1, alex)).to.equal(true);
\t\texpect(salon.addAppointment(overlapsEnd, alex)).to.equal(false);
\t\texpect(salon.addAppointment(overlapsStart, alex)).to.equal(false);
\t});

\ttest("can't add a appointment with an offered service that has an unsupported product in its products", () => {
\t\t// Matches offered `wash` via Service.equals (name, wetsHair, driesHair, time) so checkService passes,
\t\t// isolating checkProduct on the unsupported product.
\t\tconst washWithBadProduct: Service = new Service(
\t\t\t"wash",
\t\t\ttrue,
\t\t\tfalse,
\t\t\t["shampoo", "unsupported gel"],
\t\t\t15,
\t\t);
\t\tconst a: Appointment = new Appointment("kim", "kim@canada.ca", new Date(2026, 11, 26, 12, 30), [washWithBadProduct]);
\t\texpect(() => salon.addAppointment(a, alex)).to.throw();
\t});
});""",
        "edge_cases": [
            "Test both start < openTime (e.g. 09:30) and end > closeTime (e.g. 18:45 + 30 min = 19:15) so mutants checking only start time are killed.",
            "Distinguish illegal salon appointments (throws) from stylist schedule conflicts (returns false).",
            "For unsupported product, match an offered service's name/wetsHair/driesHair/time so Service.equals passes and checkProduct is actually exercised.",
            "Back-to-back appointments (10:00–10:30 and 10:30–10:45) are valid and must both return true.",
            "Always call .to.throw() with zero arguments.",
        ],
        "lesson_body": """\
> **Core idea.** A mutation-strong test suite isolates each failure mode (`checkAppointmentTime`, `checkService`, `checkProduct`, and `Stylist` overlap) and probes boundary cases like an appointment that starts inside hours but ends past closing.

### Why does the unsupported-product test need a matching offered `Service`?
`Salon.checkAppointment` runs `checkService` *before* `checkProduct`. If you invent a brand-new service name like `"keratin"`, `checkService` throws first and `checkProduct` is never reached! Because `Service.equals` compares only `name`, `wetsHair`, `driesHair`, and `time` (ignoring `products`), creating `new Service("wash", true, false, ["shampoo", "unsupported gel"], 15)` passes `checkService` and forces `checkProduct` to catch the illegal product.

### Why test an appointment starting at `18:45` for `30` minutes?
A mutant that only validates `appointmentStart <= closeTime` accepts `18:45`, whereas the spec requires the appointment to fit **fully** within `10:00–19:00` (`19:15 > 19:00` must throw).""",
        "lesson_key_points": [
            "Check both opening-time violations (`09:30`) and end-past-close violations (`18:45` + `30` min).",
            "Illegal salon appointments throw (`.to.throw()` with no args); stylist conflicts return `false`.",
            "Match an offered service's `(name, wetsHair, driesHair, time)` so `checkProduct` is tested rather than `checkService`.",
            "Adjacent zero-gap appointments (`10:00–10:30` and `10:30–10:45`) test the strict `<` boundary in `overlapsWith`.",
        ],
    },

    # 3. Task 3.0: Employee Hierarchy Design & Refactor Stylist (10 pts)
    {
        "position": 3,
        "title": "Task 3.0: Employee Hierarchy Design & Refactor Stylist (10 pts)",
        "difficulty": "medium",
        "category": "Inheritance & Hierarchy Design",
        "priority": 90,
        "tags": ["cpsc210", "mt3", "midterm3", "task3", "task3.0", "inheritance", "oop-design", "code"],
        "locator": "MT3 Exam Instructions.pdf — Task 3 & Task 3.0 (pp. 3–4, 14, 16–18)",
        "quote": (
            "Up to 10 points are available for a design for Tasks 3.1-3.4 that reduces code "
            "duplication by using extends and/or implements and/or generics to declare methods "
            "in one place and have them supported by many classes. Classes should not support "
            "public operations beyond those specified in Tasks 3.1-3.4."
        ),
        "front": """\
# Midterm 3 — Task 3.0: Employee Hierarchy Design & Refactor `Stylist` (10 pts)

### Public Operations Matrix (Tasks 3.0–3.4)
The employee system has **5 classes** (do not add any others):
- **`Employee`**: shared base abstraction (not directly tested for domain methods).
- **`Receptionist`**: `constructor(n, salary)`, `getName()`, `getPay(hours)`, `logPay(hours, logger)`
- **`Developer`**: `constructor(n, salary)`, `getName()`, `getPay(hours)`, `logPay(hours, logger)`, `addIssue(issue)`, `completeIssue(issue)`
- **`Stylist`**: `constructor(n, salary)`, `getName()`, `getPay(hours)`, `logPay(hours, logger)`, `addAppointment(appt)`, `completeNextAppointment()`
- **`SeniorStylist`**: everything `Stylist` supports + `addTeachingDay(day)`, `completeNextTeachingDay()`

### Design Constraints (Autograded)
1. Reduce code duplication by declaring shared state/methods (`name`, `hourlySalary`, `constructor`, `getName`, `getPay`) **once** in `Employee`.
2. Classes must **not** leak public operations beyond their specification (e.g., `Receptionist` must NOT have `addAppointment`; `SeniorStylist` must NOT have `addIssue`).
3. `test/employees/stylist.test.ts` must continue passing after refactoring `Stylist`.

### Task Prompt
Design `Employee` (`src/employees/employee.ts`) and refactor `Stylist` (`src/employees/stylist.ts`) to extend `Employee` without duplicating `name`, `hourlySalary`, `getName`, or `getPay`.""",
        "starter_code": f"{TS_SERVICE_READONLY}\n\n{TS_APPOINTMENT_SOLVED_READONLY}\n\n// --- src/employees/employee.ts ---\nexport class Employee {{\n\t// You can use this class in your design if you wish, or not.\n}}\n\n// --- src/employees/stylist.ts ---\n/**\n * Represents a stylist at the salon, including their name,\n * hourly pay, and information related to their appointments.\n */\nexport class Stylist {{\n\tprivate readonly name: string;\n\tprivate readonly hourlySalary: number;\n\tprivate appointments: Appointment[] = [];\n\n\tpublic constructor(n: string, salary: number) {{\n\t\tthis.name = n;\n\t\tthis.hourlySalary = salary;\n\t}}\n\n\tpublic getPay(hours: number): number {{\n\t\treturn Math.round(hours * this.hourlySalary * 100) / 100;\n\t}}\n\n\tpublic getName(): string {{\n\t\treturn this.name;\n\t}}\n\n\tpublic addAppointment(newAppointment: Appointment): boolean {{\n\t\tfor (const b of this.appointments) {{\n\t\t\tif (b.overlapsWith(newAppointment)) {{\n\t\t\t\treturn false;\n\t\t\t}}\n\t\t}}\n\t\tthis.appointments.push(newAppointment);\n\t\tthis.appointments.sort((a: Appointment, b: Appointment) => a.getStartTime().getTime() - b.getStartTime().getTime());\n\t\treturn true;\n\t}}\n\n\tpublic completeNextAppointment(): number {{\n\t\tconst completed: Appointment | undefined = this.appointments.shift();\n\t\tif (completed === undefined) {{\n\t\t\treturn 0;\n\t\t}}\n\t\tconst msWorked: number = completed.getEndTime().getTime() - completed.getStartTime().getTime();\n\t\tconst minutesWorked: number = Math.round(msWorked / 60000);\n\t\treturn minutesWorked;\n\t}}\n}}",
        "back": f"{TS_SERVICE_READONLY}\n\n{TS_APPOINTMENT_SOLVED_READONLY}\n\n// --- Solution: src/employees/employee.ts ---\n{TS_EMPLOYEE_BASE}\n\n// --- Solution: src/employees/stylist.ts ---\n{TS_STYLIST_EXTENDS_EMPLOYEE}",
        "edge_cases": [
            "Only place universal employee fields/methods (name, hourlySalary, constructor, getName, getPay) on Employee.",
            "Do NOT put appointments, teachingDays, or backlog on Employee—that would leak public operations to subclasses.",
            "Keep getPay rounding to nearest cent: Math.round(hours * this.hourlySalary * 100) / 100.",
            "Stylist constructor must call super(n, salary) and continue exporting Stylist.",
        ],
        "lesson_body": """\
> **Core idea.** Place the intersection of all roles (`name`, `hourlySalary`, `getName`, `getPay`) on `Employee`, then branch only where capabilities strictly grow (`Stylist` adds appointments, `SeniorStylist` extends `Stylist` with teaching days).

### Why can't `SeniorStylist` and `Developer` share a deeper class with `Stylist`?
Look at the public-operations matrix:
- Every role has `(name, hourlySalary, getName, getPay, logPay)`.
- `Stylist` and `SeniorStylist` both need `(addAppointment, completeNextAppointment)`.
- `Developer` has `(addIssue, completeIssue)`, while `Receptionist` has none of those extras.

If you put `addAppointment` on `Employee`, `Receptionist` and `Developer` would illegally inherit it! Keeping `Employee` focused on identity and pay lets `Receptionist`, `Developer`, and `Stylist` all extend `Employee` cleanly, while `SeniorStylist` extends `Stylist`.""",
        "lesson_key_points": [
            "Hierarchy shape: `Employee` <- {`Receptionist`, `Developer`, `Stylist` <- `SeniorStylist`}.",
            "`Employee` owns `name`, `hourlySalary`, `getName()`, and `getPay(hours)`.",
            "Keeping appointments on `Stylist` prevents leaking `addAppointment` to `Receptionist` or `Developer`.",
        ],
    },

    # 4. Task 3.1: SeniorStylist (10 pts)
    {
        "position": 4,
        "title": "Task 3.1: SeniorStylist Extending Stylist (10 pts)",
        "difficulty": "easy",
        "category": "Inheritance & Subtyping",
        "priority": 85,
        "tags": ["cpsc210", "mt3", "midterm3", "task3", "task3.1", "inheritance", "extends", "code"],
        "locator": "MT3 Exam Instructions.pdf — Task 3.1 (pp. 4, 15–16, 23–26)",
        "quote": (
            "Ensure SeniorStylist can be constructed with a name and a pay, and also supports "
            "the operations getName, getPay, addAppointment, and completeNextAppointment, with "
            "the same signatures and logic as in Stylist. SeniorStylist should continue supporting "
            "addTeachingDay and completeNextTeachingDay."
        ),
        "front": """\
# Midterm 3 — Task 3.1: `SeniorStylist` (10 pts)

### Specification
A `SeniorStylist` is a stylist who can also spend days teaching other stylists:
- Constructible with `(n: string, salary: number)`
- Supports `getName()`, `getPay(hours)`, `addAppointment(appt)`, and `completeNextAppointment()` with the **same signatures and logic** as `Stylist` (without duplicating code!)
- Continues supporting `addTeachingDay(day: Date): void` and `completeNextTeachingDay(): Date | undefined`
- Must **not** expose unrelated methods like `addIssue`

### Provided Read-Only Tests (`test/employees/seniorstylist.test.ts`)
- `addAppointment`: empty list, end-overlap, non-overlapping, start-overlap
- `completeNextAppointment`: earliest-first even if booked out of order, returns `0` when empty
- `getPay` (`1 hr`, `5 hrs * 20.5`), `getName`
- `addTeachingDay` / `completeNextTeachingDay` (returns dates sorted chronologically, `undefined` when empty)""",
        "starter_code": f"{TS_SERVICE_READONLY}\n\n{TS_APPOINTMENT_SOLVED_READONLY}\n\n// --- Provided base classes: employee.ts & stylist.ts ---\n{TS_EMPLOYEE_BASE}\n\n{TS_STYLIST_EXTENDS_EMPLOYEE}\n\n// --- Complete src/employees/seniorstylist.ts ---\nexport class SeniorStylist {{\n\t// Days that this senior stylist is meant to spend teaching/mentoring\n\t// junior stylists.\n\tprivate teachingDays: Date[] = [];\n\n\t// TODO (Task 3.1): support constructor, getName, getPay, addAppointment,\n\t// and completeNextAppointment with the same signatures and logic as in Stylist\n\n\tpublic addTeachingDay(day: Date): void {{\n\t\tconst dayOnly: Date = new Date(day.getFullYear(), day.getMonth(), day.getDate());\n\t\tthis.teachingDays.push(dayOnly);\n\t\tthis.teachingDays.sort((a: Date, b: Date) => a.getTime() - b.getTime());\n\t}}\n\n\tpublic completeNextTeachingDay(): Date | undefined {{\n\t\treturn this.teachingDays.shift();\n\t}}\n}}",
        "back": f"{TS_SERVICE_READONLY}\n\n{TS_APPOINTMENT_SOLVED_READONLY}\n\n// --- Provided base classes: employee.ts & stylist.ts ---\n{TS_EMPLOYEE_BASE}\n\n{TS_STYLIST_EXTENDS_EMPLOYEE}\n\n// --- Solution: src/employees/seniorstylist.ts ---\nexport class SeniorStylist extends Stylist {{\n\t// Days that this senior stylist is meant to spend teaching/mentoring\n\t// junior stylists.\n\tprivate teachingDays: Date[] = [];\n\n\tpublic constructor(n: string, salary: number) {{\n\t\tsuper(n, salary);\n\t}}\n\n\tpublic addTeachingDay(day: Date): void {{\n\t\tconst dayOnly: Date = new Date(day.getFullYear(), day.getMonth(), day.getDate());\n\t\tthis.teachingDays.push(dayOnly);\n\t\tthis.teachingDays.sort((a: Date, b: Date) => a.getTime() - b.getTime());\n\t}}\n\n\tpublic completeNextTeachingDay(): Date | undefined {{\n\t\treturn this.teachingDays.shift();\n\t}}\n}}",
        "edge_cases": [
            "SeniorStylist must extend Stylist (not Employee directly) so addAppointment and completeNextAppointment are inherited without duplication.",
            "Call super(n, salary) in constructor(n: string, salary: number).",
            "Keep addTeachingDay and completeNextTeachingDay intact.",
        ],
        "lesson_body": """\
> **Core idea.** Extending `Stylist` gives `SeniorStylist` both `Employee` operations (`getName`, `getPay`, and later `logPay`) and `Stylist` operations (`addAppointment`, `completeNextAppointment`) with zero duplicated code.

### Why `extends Stylist` instead of `extends Employee`?
Every `SeniorStylist` **is-a** `Stylist`—not only does it share `Stylist`'s exact `addAppointment` and `completeNextAppointment` implementation, it is also assignable to `Stylist` when passed to `Salon.addAppointment(appointment, stylist)`. Extending `Employee` directly would force you to copy-paste `appointments` and both appointment methods, losing Task 3.0 design points.""",
        "lesson_key_points": [
            "`SeniorStylist extends Stylist` inherits both `Employee` and `Stylist` contracts.",
            "`SeniorStylist` is Liskov-substitutable wherever a `Stylist` (such as `Salon.addAppointment`) is expected.",
            "Only `teachingDays` and the two teaching-day methods live on `SeniorStylist`.",
        ],
    },

    # 5. Task 3.2: Receptionist (10 pts)
    {
        "position": 5,
        "title": "Task 3.2: Receptionist Extending Employee (10 pts)",
        "difficulty": "easy",
        "category": "Inheritance & Subtyping",
        "priority": 85,
        "tags": ["cpsc210", "mt3", "midterm3", "task3", "task3.2", "inheritance", "extends", "code"],
        "locator": "MT3 Exam Instructions.pdf — Task 3.2 (pp. 4, 14–15, 23)",
        "quote": (
            "Receptionists also work at this salon, but appointments (or teaching days) cannot "
            "be added to receptionists. Ensure Receptionist can be constructed with a name and a pay, "
            "and supports the operations getName, getPay, with the same signatures and logic as in Stylist."
        ),
        "front": """\
# Midterm 3 — Task 3.2: `Receptionist` (10 pts)

### Specification
Receptionists work at the salon, but appointments, teaching days, and issues cannot be added to them:
- Constructible with `(n: string, salary: number)`
- Supports `getName(): string` and `getPay(hours: number): number` with the same signatures and logic as `Stylist`
- Must **not** support `addAppointment`, `completeNextAppointment`, `addTeachingDay`, or `addIssue`

### Provided Read-Only Tests (`test/employees/receptionist.test.ts`)
- `getPay(1)` equals base pay; `getPay(5)` close to `20.5 * 5`
- `getName()` returns `"Alex"`""",
        "starter_code": f"// --- Provided base class: src/employees/employee.ts ---\n{TS_EMPLOYEE_BASE}\n\n// --- Complete src/employees/receptionist.ts ---\n/**\n * Represents a receptionist at the salon, with a name and hourly pay.\n */\nexport class Receptionist {{\n\t// TODO (Task 3.2): support constructor, getName, and getPay with\n\t// the same signatures and logic as in Stylist\n}}",
        "back": f"// --- Provided base class: src/employees/employee.ts ---\n{TS_EMPLOYEE_BASE}\n\n// --- Solution: src/employees/receptionist.ts ---\n/**\n * Represents a receptionist at the salon, with a name and hourly pay.\n */\nexport class Receptionist extends Employee {{\n\tpublic constructor(n: string, salary: number) {{\n\t\tsuper(n, salary);\n\t}}\n}}",
        "edge_cases": [
            "Receptionist must extend Employee (never Stylist) so appointment methods are not exposed.",
            "Do not duplicate name, hourlySalary, getName, or getPay inside Receptionist.",
        ],
        "lesson_body": """\
> **Core idea.** A subclass whose body is just `constructor(n, salary) { super(n, salary); }` is often the cleanest sign that your base class `Employee` captured the shared abstraction accurately.

### Why keep `Receptionist` distinct from `Employee`?
Even though `Receptionist` currently adds no extra methods beyond `Employee`, keeping `Receptionist` as its own concrete subclass preserves domain identity (`Receptionist` vs `Developer` vs `Stylist`), lets `Employee` stay `abstract`, and gives future receptionist-specific features (e.g., desk shifts or phone extensions) a clean home without affecting `Stylist` or `Developer`.""",
        "lesson_key_points": [
            "`Receptionist extends Employee` inherits `getName()` and `getPay(hours)` with zero duplication.",
            "Because it extends `Employee` (not `Stylist`), `addAppointment` is not present on `Receptionist`.",
        ],
    },

    # 6. Task 3.3: Developer (10 pts)
    {
        "position": 6,
        "title": "Task 3.3: Developer Extending Employee (10 pts)",
        "difficulty": "easy",
        "category": "Inheritance & Subtyping",
        "priority": 85,
        "tags": ["cpsc210", "mt3", "midterm3", "task3", "task3.3", "inheritance", "extends", "code"],
        "locator": "MT3 Exam Instructions.pdf — Task 3.3 (pp. 5, 13–14, 21–22)",
        "quote": (
            "Ensure Developer can be constructed with a name and a pay, and also supports the "
            "operations getName, getPay, with the same signatures and logic as in Stylist. "
            "Developer should continue supporting addIssue and completeIssue."
        ),
        "front": """\
# Midterm 3 — Task 3.3: `Developer` (10 pts)

### Specification
A developer maintains the salon software system and tracks issues on a backlog:
- Constructible with `(n: string, salary: number)`
- Supports `getName(): string` and `getPay(hours: number): number` with the same signatures and logic as `Stylist`
- Continues supporting `addIssue(issue: string): boolean` and `completeIssue(issue: string): boolean`
- Must **not** support `addAppointment` or `addTeachingDay`

### Provided Read-Only Tests (`test/employees/developer.test.ts`)
- `getPay(1)` and `getPay(5)`
- `getName()`
- `addIssue` rejects duplicate issue names (`false`) and accepts distinct ones (`true`)
- `completeIssue` returns `true` once per added issue, then `false`""",
        "starter_code": f"// --- Provided base class: src/employees/employee.ts ---\n{TS_EMPLOYEE_BASE}\n\n// --- Complete src/employees/developer.ts ---\n/**\n * Represents a web developer at the salon, including their name,\n * hourly pay, and information related to the issues they have\n * on their backlog.\n */\nexport class Developer {{\n\t// backlog of issues this developer has to deal with.\n\tprivate backlog: string[] = [];\n\n\t// TODO (Task 3.3): support constructor, getName, getPay with\n\t// the same signatures and logic as in Stylist.\n\n\tpublic addIssue(issue: string): boolean {{\n\t\tconst issueIndex = this.backlog.indexOf(issue);\n\t\tif (issueIndex === -1) {{\n\t\t\tthis.backlog.push(issue);\n\t\t\treturn true;\n\t\t}} else {{\n\t\t\treturn false;\n\t\t}}\n\t}}\n\n\tpublic completeIssue(issue: string): boolean {{\n\t\tconst issueIndex = this.backlog.indexOf(issue);\n\t\tif (issueIndex === -1) {{\n\t\t\treturn false;\n\t\t}} else {{\n\t\t\tthis.backlog.splice(issueIndex, 1);\n\t\t\treturn true;\n\t\t}}\n\t}}\n}}",
        "back": f"// --- Provided base class: src/employees/employee.ts ---\n{TS_EMPLOYEE_BASE}\n\n// --- Solution: src/employees/developer.ts ---\n/**\n * Represents a web developer at the salon, including their name,\n * hourly pay, and information related to the issues they have\n * on their backlog.\n */\nexport class Developer extends Employee {{\n\t// backlog of issues this developer has to deal with.\n\tprivate backlog: string[] = [];\n\n\tpublic constructor(n: string, salary: number) {{\n\t\tsuper(n, salary);\n\t}}\n\n\tpublic addIssue(issue: string): boolean {{\n\t\tconst issueIndex = this.backlog.indexOf(issue);\n\t\tif (issueIndex === -1) {{\n\t\t\tthis.backlog.push(issue);\n\t\t\treturn true;\n\t\t}} else {{\n\t\t\treturn false;\n\t\t}}\n\t}}\n\n\tpublic completeIssue(issue: string): boolean {{\n\t\tconst issueIndex = this.backlog.indexOf(issue);\n\t\tif (issueIndex === -1) {{\n\t\t\treturn false;\n\t\t}} else {{\n\t\t\tthis.backlog.splice(issueIndex, 1);\n\t\t\treturn true;\n\t\t}}\n\t}}\n}}",
        "edge_cases": [
            "Developer must extend Employee (not Stylist).",
            "Call super(n, salary) in constructor(n: string, salary: number).",
            "Keep backlog, addIssue, and completeIssue unchanged.",
        ],
        "lesson_body": """\
> **Core idea.** Sibling subclasses (`Developer`, `Receptionist`, `Stylist`) share identity and pay through `Employee` while encapsulating completely disjoint domain state (`backlog` vs `appointments`).

### Why keep `backlog` private on `Developer`?
No other employee type has an issue backlog. Keeping `private backlog: string[] = []`, `addIssue`, and `completeIssue` scoped exclusively to `Developer` guarantees that `Stylist`, `SeniorStylist`, and `Receptionist` never expose issue-tracking operations.""",
        "lesson_key_points": [
            "`Developer extends Employee` inherits `getName()` and `getPay(hours)` without duplicating fields.",
            "`backlog`, `addIssue`, and `completeIssue` stay strictly encapsulated on `Developer`.",
        ],
    },

    # 7. Task 3.4: Pay Logging + Tests (10 pts) — dual-axis (implementation + tests)
    {
        "position": 7,
        "title": "Task 3.4: Implement & Test Employee.logPay() (10 pts)",
        "difficulty": "medium",
        "category": "Polymorphism, Callbacks & Testing",
        "priority": 95,
        "tags": ["cpsc210", "mt3", "midterm3", "task3", "task3.4", "polymorphism", "callbacks", "vitest", "testing", "code"],
        "locator": "MT3 Exam Instructions.pdf — Task 3.4 (pp. 5, 13–17, 22)",
        "quote": (
            "ensure that Developer, Receptionist, SeniorStylist and Stylist all support the method: "
            "logPay(hours: number, logger: (name: string, pay: number) => void): void. "
            "test that logPay works for each of these employee types in test/employees/logpay.test.ts."
        ),
        "front": """\
# Midterm 3 — Task 3.4: Pay Logging (`logPay`) & Tests (10 pts)

### Part A — Implementation (Solution Editor)
Ensure that `Developer`, `Receptionist`, `SeniorStylist`, and `Stylist` **all** support:
```ts
logPay(hours: number, logger: (name: string, pay: number) => void): void
```
- `logPay` takes a number of hours worked (`hours`) and a callback function (`logger`).
- It calls `logger` with the employee's name and that employee's pay for `hours` hours.
- **Design rule (Task 3.0)**: declare `logPay` **once** on `Employee` so all four subclasses inherit it!

### Part B — Unit Tests (Tests Editor: `test/employees/logpay.test.ts`)
Write tests verifying that `logPay` works for **each** of the 4 employee types:
- `Developer`
- `Receptionist`
- `SeniorStylist`
- `Stylist`

Because `logPay` returns `void`, pass a **recording callback** `(name: string, pay: number) => { ... }` and assert both that `logger` was called the expected number of times and that it received the exact `(name, pay)` arguments (including cent-rounding via `getPay`).""",
        "starter_code": f"""\
{TS_SERVICE_READONLY}

{TS_APPOINTMENT_SOLVED_READONLY}

// --- src/employees/employee.ts ---
export abstract class Employee {{
\tprivate readonly name: string;
\tprivate readonly hourlySalary: number;

\tpublic constructor(n: string, salary: number) {{
\t\tthis.name = n;
\t\tthis.hourlySalary = salary;
\t}}

\tpublic getPay(hours: number): number {{
\t\treturn Math.round(hours * this.hourlySalary * 100) / 100;
\t}}

\tpublic getName(): string {{
\t\treturn this.name;
\t}}

\t// TODO (Task 3.4): support logPay as described
}}

// --- src/employees/stylist.ts ---
{TS_STYLIST_EXTENDS_EMPLOYEE}

// --- src/employees/seniorstylist.ts ---
export class SeniorStylist extends Stylist {{
\tprivate teachingDays: Date[] = [];

\tpublic constructor(n: string, salary: number) {{
\t\tsuper(n, salary);
\t}}

\tpublic addTeachingDay(day: Date): void {{
\t\tconst dayOnly: Date = new Date(day.getFullYear(), day.getMonth(), day.getDate());
\t\tthis.teachingDays.push(dayOnly);
\t\tthis.teachingDays.sort((a: Date, b: Date) => a.getTime() - b.getTime());
\t}}

\tpublic completeNextTeachingDay(): Date | undefined {{
\t\treturn this.teachingDays.shift();
\t}}
}}

// --- src/employees/receptionist.ts ---
export class Receptionist extends Employee {{
\tpublic constructor(n: string, salary: number) {{
\t\tsuper(n, salary);
\t}}
}}

// --- src/employees/developer.ts ---
export class Developer extends Employee {{
\tprivate backlog: string[] = [];

\tpublic constructor(n: string, salary: number) {{
\t\tsuper(n, salary);
\t}}

\tpublic addIssue(issue: string): boolean {{
\t\tconst issueIndex = this.backlog.indexOf(issue);
\t\tif (issueIndex === -1) {{
\t\t\tthis.backlog.push(issue);
\t\t\treturn true;
\t\t}}
\t\treturn false;
\t}}

\tpublic completeIssue(issue: string): boolean {{
\t\tconst issueIndex = this.backlog.indexOf(issue);
\t\tif (issueIndex === -1) {{
\t\t\treturn false;
\t\t}}
\t\tthis.backlog.splice(issueIndex, 1);
\t\treturn true;
\t}}
}}""",
        "back": f"""\
{TS_SERVICE_READONLY}

{TS_APPOINTMENT_SOLVED_READONLY}

// --- Solution: src/employees/employee.ts ---
export abstract class Employee {{
\tprivate readonly name: string;
\tprivate readonly hourlySalary: number;

\tpublic constructor(n: string, salary: number) {{
\t\tthis.name = n;
\t\tthis.hourlySalary = salary;
\t}}

\tpublic getPay(hours: number): number {{
\t\treturn Math.round(hours * this.hourlySalary * 100) / 100;
\t}}

\tpublic getName(): string {{
\t\treturn this.name;
\t}}

\tpublic logPay(hours: number, logger: (name: string, pay: number) => void): void {{
\t\tlogger(this.getName(), this.getPay(hours));
\t}}
}}

// --- src/employees/stylist.ts ---
{TS_STYLIST_EXTENDS_EMPLOYEE}

// --- src/employees/seniorstylist.ts ---
export class SeniorStylist extends Stylist {{
\tprivate teachingDays: Date[] = [];

\tpublic constructor(n: string, salary: number) {{
\t\tsuper(n, salary);
\t}}

\tpublic addTeachingDay(day: Date): void {{
\t\tconst dayOnly: Date = new Date(day.getFullYear(), day.getMonth(), day.getDate());
\t\tthis.teachingDays.push(dayOnly);
\t\tthis.teachingDays.sort((a: Date, b: Date) => a.getTime() - b.getTime());
\t}}

\tpublic completeNextTeachingDay(): Date | undefined {{
\t\treturn this.teachingDays.shift();
\t}}
}}

// --- src/employees/receptionist.ts ---
export class Receptionist extends Employee {{
\tpublic constructor(n: string, salary: number) {{
\t\tsuper(n, salary);
\t}}
}}

// --- src/employees/developer.ts ---
export class Developer extends Employee {{
\tprivate backlog: string[] = [];

\tpublic constructor(n: string, salary: number) {{
\t\tsuper(n, salary);
\t}}

\tpublic addIssue(issue: string): boolean {{
\t\tconst issueIndex = this.backlog.indexOf(issue);
\t\tif (issueIndex === -1) {{
\t\t\tthis.backlog.push(issue);
\t\t\treturn true;
\t\t}}
\t\treturn false;
\t}}

\tpublic completeIssue(issue: string): boolean {{
\t\tconst issueIndex = this.backlog.indexOf(issue);
\t\tif (issueIndex === -1) {{
\t\t\treturn false;
\t\t}}
\t\tthis.backlog.splice(issueIndex, 1);
\t\treturn true;
\t}}
}}""",
        "starter_tests": """\
import { describe, expect, test } from "vitest";

import { Developer } from "../../src/employees/developer";
import { Employee } from "../../src/employees/employee";
import { Receptionist } from "../../src/employees/receptionist";
import { SeniorStylist } from "../../src/employees/seniorstylist";
import { Stylist } from "../../src/employees/stylist";

describe("logPay", () => {
\t// TODO: Task 3.4 test that logPay works over all employee types.
\t// test.todo("add test(s) that logPay works over all employee types")
});""",
        "reference_tests": """\
import { describe, expect, test } from "vitest";

import { Developer } from "../../src/employees/developer";
import { Employee } from "../../src/employees/employee";
import { Receptionist } from "../../src/employees/receptionist";
import { SeniorStylist } from "../../src/employees/seniorstylist";
import { Stylist } from "../../src/employees/stylist";

describe("logPay", () => {
\ttest("logs name and rounded pay for Developer", () => {
\t\tconst dev: Developer = new Developer("Ada", 40.5);
\t\tconst logged: Array<{ name: string; pay: number }> = [];
\t\tdev.logPay(3, (name: string, pay: number) => {
\t\t\tlogged.push({ name, pay });
\t\t});
\t\texpect(logged).to.deep.equal([{ name: "Ada", pay: 121.5 }]);
\t});

\ttest("logs name and rounded pay for Receptionist", () => {
\t\tconst rec: Receptionist = new Receptionist("Bea", 22);
\t\tconst logged: Array<{ name: string; pay: number }> = [];
\t\trec.logPay(1 / 3, (name: string, pay: number) => {
\t\t\tlogged.push({ name, pay });
\t\t});
\t\texpect(logged).to.deep.equal([{ name: "Bea", pay: 7.33 }]);
\t});

\ttest("logs name and rounded pay for Stylist", () => {
\t\tconst stylist: Stylist = new Stylist("Cam", 30);
\t\tconst logged: Array<{ name: string; pay: number }> = [];
\t\tstylist.logPay(2.5, (name: string, pay: number) => {
\t\t\tlogged.push({ name, pay });
\t\t});
\t\texpect(logged).to.deep.equal([{ name: "Cam", pay: 75 }]);
\t});

\ttest("logs name and rounded pay for SeniorStylist", () => {
\t\tconst senior: SeniorStylist = new SeniorStylist("Dee", 45);
\t\tconst logged: Array<{ name: string; pay: number }> = [];
\t\tsenior.logPay(4, (name: string, pay: number) => {
\t\t\tlogged.push({ name, pay });
\t\t});
\t\texpect(logged).to.deep.equal([{ name: "Dee", pay: 180 }]);
\t});

\ttest("works polymorphically across an Employee[] roster", () => {
\t\tconst staff: Employee[] = [
\t\t\tnew Developer("Ada", 40),
\t\t\tnew Receptionist("Bea", 20),
\t\t\tnew Stylist("Cam", 25),
\t\t\tnew SeniorStylist("Dee", 35),
\t\t];
\t\tconst logged: Array<{ name: string; pay: number }> = [];
\t\tconst record = (name: string, pay: number) => {
\t\t\tlogged.push({ name, pay });
\t\t};
\t\tfor (const emp of staff) {
\t\t\temp.logPay(2, record);
\t\t}
\t\texpect(logged).to.deep.equal([
\t\t\t{ name: "Ada", pay: 80 },
\t\t\t{ name: "Bea", pay: 40 },
\t\t\t{ name: "Cam", pay: 50 },
\t\t\t{ name: "Dee", pay: 70 },
\t\t]);
\t});
});""",
        "edge_cases": [
            "Implement logPay ONCE on Employee using this.getName() and this.getPay(hours).",
            "Do NOT duplicate logPay in Developer, Receptionist, Stylist, or SeniorStylist.",
            "Tests must assert logger was actually called (if you only assert inside the callback without checking call count/recorded array, an empty logPay() body would falsely pass!).",
            "Test all 4 concrete employee subclasses plus fractional hours rounding.",
        ],
        "lesson_body": """\
> **Core idea.** Because every employee subclass inherits from `Employee`, adding `logPay` **once** on `Employee` automatically equips all four classes—and testing a `void` callback requires a **recording test double** verified *outside* the callback.

### Trap to avoid when testing `void` callbacks
If you write `emp.logPay(2, (n, p) => { expect(n).to.equal("Ada"); })` without asserting outside the callback that `logger` ran, an empty `logPay() {}` mutant passes silently because the inner `expect` never executes! Always push into an array or increment a counter and assert `expect(logged).to.deep.equal([...])` after `logPay` returns.""",
        "lesson_key_points": [
            "Declare `logPay(hours, logger)` once on `Employee`, calling `logger(this.getName(), this.getPay(hours))`.",
            "Use a recording double (`logged.push({ name, pay })`) and assert `logged` outside the callback.",
            "Cover all four concrete classes: `Developer`, `Receptionist`, `Stylist`, and `SeniorStylist`.",
        ],
    },
]


# ── Textbook Citations & 3-Tier Socratic Parsimony Lessons ──────────────────────

SOCRATIC_BY_POSITION: dict[int, dict] = {
    1: {
        "textbook_locator": "Software Construction Textbook — Ch 05: Arrays and Iteration (pp. 110–113)",
        "textbook_quote": (
            "Prefer the named operation whenever the task is exactly a transform (map), "
            "a selection (filter), a summary (reduce), or a first-match search (find)... "
            "write a loop when the computation does not fit a named pattern: when it relates "
            "elements to one another, or when one pass must answer a question no single named operation can."
        ),
        "tiers": {
            "easy": {
                "body": """\
> **Core idea.** Check every service in the appointment to answer two yes/no questions—did hair get wet, and did hair get dried—before deciding whether to suggest `"blow dry"`.

### Why can't `suggestService` return `"blow dry"` as soon as it sees a wash?
Because a drying service might appear later in the list, or even on the very same combo service! Returning `"blow dry"` when `s.wetsHair` is true fails on `[wash, dry]` because the loop stops before reaching `dry`, and fails on `[cutCombo]` because `cutCombo` both wets and dries hair. Scanning the whole `services` array with two flags avoids any order bug:

```ts
let hairGetsWet = false;
let hairGetsDried = false;
for (const s of this.services) {
\tif (s.wetsHair) hairGetsWet = true;   // remember any service that wets hair
\tif (s.driesHair) hairGetsDried = true; // remember any service that dries hair
}
return hairGetsWet && !hairGetsDried ? "blow dry" : ""; // decide only after seeing all services
```

### What does `suggestService` return when there are no wetting services or multiple washes?
It returns `""` whenever hair never gets wet, and it also returns `""` when at least one service dries hair regardless of how many washes happened. Two washes (`wash` and `highlights`) followed or preceded by a single `dry` still leaves `hairGetsDried === true`, so `"blow dry"` is only returned when `hairGetsWet && !hairGetsDried`. Checking both flags after the loop handles empty lists (`[]`), single-service appointments, and arbitrary service orders identically.

> **Think it through:** What would happen if `[dry, cut, highlights]` were checked with a single boolean `needsDry` that flips to `true` on `wetsHair` and `false` on `driesHair`?""",
                "key_points": [
                    "Track two boolean flags (`hairGetsWet`, `hairGetsDried`) across the full `services` array.",
                    "Return `\"blow dry\"` only after checking all services when `hairGetsWet && !hairGetsDried`.",
                    "A combo service (`wetsHair: true, driesHair: true`) sets both flags and returns `\"\"`.",
                    "Never flip one flag back and forth because `dry` may appear before `highlights`.",
                ],
            },
            "medium": {
                "body": """\
> **Core idea.** `suggestService` combines two independent existential checks over `this.services`, which is why either a single-pass `for..of` loop with two flags or two `.some(...)` calls is safe while early returns are not.

### How does Chapter 5's loop-vs-named-operation rule apply to `suggestService`?
Chapter 5 distinguishes named operations (`map`, `filter`, `reduce`, `find`) from explicit `for..of` loops when one pass must answer a question no single named operation expresses directly. Here `suggestService` asks whether **any** element wets hair *and* **no** element dries hair—either one `for..of` loop accumulating two independent flags or two `.some(...)` checks captures both quantifiers cleanly without coupling to element order:

```ts
// Equivalent existential form: some service wets && no service dries
public suggestService(): string {
\tconst wets = this.services.some((s: Service) => s.wetsHair);  // true if any service wets
\tconst dries = this.services.some((s: Service) => s.driesHair); // true if any service dries
\treturn wets && !dries ? "blow dry" : ""; // order-independent across all services
}
```

### Why does a stateful single-flag toggle break on `[dry, cut, highlights]`?
Because sequential toggling assumes drying always happens *after* wetting in the array, whereas `Appointment` represents an unordered set of services for a booking. If you set `needsDry = false` upon seeing `dry` at index `0` and then set `needsDry = true` upon seeing `highlights` at index `2`, you falsely suggest `"blow dry"` even though the appointment already includes `dry`.

> **Think it through:** Which single test in `service.test.ts` catches a `needsDry` toggle implementation, and why do combo services (`wetsHair && driesHair`) still work only if both `if` branches run independently (no `else if`)?""",
                "key_points": [
                    "Ch 5: use a `for..of` loop or two `.some(...)` predicates to evaluate independent existential properties.",
                    "Using `if (s.wetsHair)` and a separate `if (s.driesHair)` (never `else if`) handles combo services.",
                    "Two independent flags guarantee commutativity across any service permutation.",
                ],
            },
            "hard": {
                "body": """\
> **Core idea.** `suggestService` evaluates a first-order formula over a finite multiset—`(∃s. wetsHair) ∧ ¬(∃s. driesHair)`—so its implementation must be order-invariant and avoid `else if` mutual exclusion.

### What subtle bug arises from `else if (s.driesHair)` inside a `for..of` loop?
A combo `Service` (`wetsHair === true && driesHair === true`) satisfies both predicates simultaneously, so making the second check `else if` skips `hairGetsDried = true` whenever `s.wetsHair` is true. That single bug turns `makeTestAppointment([cutCombo])` from `""` into `"blow dry"`, even though `cutCombo` explicitly models a wash, cut, and blow-dry package:

```ts
for (const s of this.services) {
\tif (s.wetsHair) hairGetsWet = true;
\t// Must NOT be `else if`: a combo service sets both wetsHair and driesHair to true
\tif (s.driesHair) hairGetsDried = true;
}
return hairGetsWet && !hairGetsDried ? "blow dry" : "";
```

### Why should `suggestService` read `this.services` directly or avoid mutating `getServices()`?
Because `suggestService` is a pure query (`const`) over `Appointment`'s invariant that `services` is a list of `Service` objects, and mutating or sorting `this.services` would alter appointment inspection order for callers. Calling `getServices()` creates a defensive shallow copy per Chapter 12, which is harmless here, while iterating `this.services` directly inside the class avoids extra allocation while preserving encapsulation.

> **Think it through:** If `Service` gained a third boolean `bleachesHair` that also required a conditioning mask unless `conditionsHair` were true, how would two independent `for..of` flags scale compared to `.some()` predicates?""",
                "key_points": [
                    "Predicate `(∃s. wetsHair) ∧ ¬(∃s. driesHair)` is permutation-invariant over `services`.",
                    "`if` + `else if` fails on combo services (`wetsHair: true, driesHair: true`).",
                    "`suggestService` must remain a pure, non-mutating query over `this.services`.",
                ],
            },
        },
    },

    2: {
        "textbook_locator": "Software Construction Textbook — Ch 08 (p. 170), Ch 09 (pp. 198, 202–208), Ch 13 (p. 268)",
        "textbook_quote": (
            ".to.throw needs to observe the execution of the function to determine if it throws: "
            "it cannot simply examine the return value, because when a function throws, "
            "there is no return value (recall Chapter 8)"
        ),
        "tiers": {
            "easy": {
                "body": """\
> **Core idea.** Testing `Salon.addAppointment` means checking both paths when it throws (bad hours or bad product) and both paths when it returns a boolean (non-conflicting `true` vs overlapping `false`).

### Why must `.to.throw()` wrap `salon.addAppointment(a, alex)` inside `() =>`?
Because when a function throws an error, it never finishes returning a value—if you wrote `expect(salon.addAppointment(a, alex)).to.throw()`, the crash would happen *before* `expect` even starts! Chapter 9 explains that wrapping the call in `() => salon.addAppointment(a, alex)` lets `expect` run the function inside its own `try/catch` and verify that an exception occurred:

```ts
// Wrap throwing calls in () => so expect can catch the exception
const badTime = new Appointment("kim", "kim@canada.ca", new Date(2026, 11, 26, 18, 45), [cut]);
expect(() => salon.addAppointment(badTime, alex)).to.throw(); // 18:45 + 30m = 19:15 > 19:00

// Non-throwing calls return a boolean directly—do NOT wrap in () =>
expect(salon.addAppointment(validAppt, alex)).to.equal(true);
```

### How do you test an offered service that uses an unsupported product?
Create a `Service` with the exact same `name`, `wetsHair`, `driesHair`, and `time` as an offered service like `wash`, and put an illegal product in its array. Because `Salon` checks the service list before checking products, reusing `"wash"`'s metadata ensures the service check passes so the product check is actually the part that throws.

> **Think it through:** Why does an appointment starting at `18:45` with `cut` (`30` minutes) fail even though `18:45` is before the `19:00` closing time?""",
                "key_points": [
                    "Wrap throwing calls in `() => ...` and call `.to.throw()` with no argument.",
                    "Test both start-before-open (`09:30`) and end-after-close (`18:45` + `30`m = `19:15`).",
                    "Match an offered service's `(name, wetsHair, driesHair, time)` to reach `checkProduct`.",
                    "Stylist overlap returns `false` instead of throwing.",
                ],
            },
            "medium": {
                "body": """\
> **Core idea.** A mutation-strong suite for `Salon.addAppointment` separates illegal-appointment exceptions from stylist-conflict `false` returns, probes both time boundaries, and bypasses `checkService` to isolate `checkProduct`.

### Why does the unsupported-product test fail to kill `checkProduct` mutants if you invent a new service?
Because `Salon.checkAppointment` runs `checkService` *before* `checkProduct`, and `Service.equals` compares abstract value without products (`name`, `wetsHair`, `driesHair`, `time` per Chapter 13). Passing an unrecognized service name trips `checkService` immediately and throws before `checkProduct` ever runs, leaving `checkProduct` completely unexercised—so a mutant deleting `checkProduct` would still pass! Matching `wash`'s four fields isolates `checkProduct`:

```ts
// Service.equals ignores products, so checkService passes and checkProduct is forced to fire
const badProductWash = new Service("wash", true, false, ["shampoo", "unsupported gel"], 15);
const appt = new Appointment("kim", "kim@canada.ca", new Date(2026, 11, 26, 12, 30), [badProductWash]);
expect(() => salon.addAppointment(appt, alex)).to.throw(); // no argument per Task 2 spec
```

### How do you partition `checkAppointmentTime` and `overlapsWith` against boundary mutants?
Chapter 9 emphasizes testing boundaries between equivalence classes, not just interior points. Testing `09:30` (before `10:00`) and `18:45` with a `30`-minute `cut` (starts inside, ends at `19:15 > 19:00`) catches mutants that drop either `appointmentStart` or `appointmentEnd` checks, while back-to-back `10:00–10:30` and `10:30–10:45` appointments verify the zero-gap `<` boundary in `overlapsWith`.

> **Think it through:** In `"can't add a conflicting appointment to a stylist"`, why is it worth testing both an appointment overlapping the *end* of `a1` and one overlapping the *start* of `a1`?""",
                "key_points": [
                    "Ch 9: wrap throwing calls in `() =>` because throwing produces no return value (Ch 8).",
                    "Ch 13: `Service.equals` ignores `products`, letting a modified `wash` isolate `checkProduct`.",
                    "Probe `appointmentEnd > closeTime` (`18:45 + 30m`) and zero-gap `10:00–10:30` / `10:30–10:45`.",
                ],
            },
            "hard": {
                "body": """\
> **Core idea.** Mutation grading deletes or flips individual checks inside `Salon` and `Stylist`; only tests that isolate each guard (`openTime`, `closeTime`, `checkProduct`, `overlapsWith` symmetry) kill every mutant.

### Which specific mutants survive a shallow `Salon.addAppointment` test suite?
A suite that only tests `08:00` for business hours lets a mutant deleting `assert(appointmentEnd <= this.closeTime)` pass, and a suite that never tests back-to-back bookings lets a mutant replacing `<` with `<=` in `overlapsWith` survive. Worse, a suite calling `expect(salon.addAppointment(...))` expecting `false` on an invalid product instead of `.to.throw()` breaks the exception-vs-Result contract from Chapter 8:

```ts
// Kills: (1) missing end <= closeTime check, (2) <= vs < in overlapsWith, (3) missing checkProduct
const runsPast = new Appointment("mira", "mira@canada.ca", new Date(2026, 11, 26, 18, 45), [cut]);
expect(() => salon.addAppointment(runsPast, alex)).to.throw(); // 19:15 > 19:00
expect(salon.addAppointment(new Appointment("a", "a@c.ca", new Date(2026, 11, 26, 10, 0), [cut]), alex)).to.equal(true);
expect(salon.addAppointment(new Appointment("b", "b@c.ca", new Date(2026, 11, 26, 10, 30), [wash]), alex)).to.equal(true);
```

### Why does Task 2 forbid passing an argument to `.to.throw()`?
Because error message text is an implementation detail outside the public contract unless specified otherwise. Pinning an exact message string couples tests to wording like `"Invalid product"` rather than the behavioural guarantee that illegal appointments throw, making valid refactors fail brittlely (Chapter 9 regression vs brittleness).

> **Think it through:** If `Salon.checkAppointmentTime` were mutated to check only `appointmentStart >= this.openTime && appointmentEnd <= this.closeTime`, would `19:30` or `09:30` catch it—and what edge case could only be caught if `cut` had `0` or negative duration?""",
                "key_points": [
                    "Kill `appointmentEnd <= closeTime` mutants with an appointment starting inside hours and ending past `19:00`.",
                    "Kill `<=` overlap mutants with zero-gap back-to-back appointments (`10:00–10:30` + `10:30–10:45`).",
                    "Call `.to.throw()` without an argument so tests do not couple to private error message wording.",
                ],
            },
        },
    },

    3: {
        "textbook_locator": "Software Construction Textbook — Ch 14 (pp. 286–287) & Ch 15: Extending Behaviour (pp. 292–295, 303)",
        "textbook_quote": (
            "An abstract class cannot be instantiated: new BaseNotifier() is a compile error, "
            "because the class exists only to be extended... use inheritance only when one class "
            "truly is a kind of another and shares a stable core of behaviour"
        ),
        "tiers": {
            "easy": {
                "body": """\
> **Core idea.** Move the fields and methods that *every* employee shares (`name`, `hourlySalary`, `getName`, `getPay`) into `Employee`, and let `Stylist` extend `Employee` to keep only its appointment code.

### What belongs in `Employee` and what stays in `Stylist`?
`Employee` holds the parts common to all four roles—`name`, `hourlySalary`, `constructor(n, salary)`, `getName()`, and `getPay(hours)`—while `Stylist` keeps `appointments`, `addAppointment`, and `completeNextAppointment`. Putting `appointments` in `Employee` would wrongly give `Receptionist` and `Developer` appointment methods they are forbidden to have, so `Stylist` calls `super(n, salary)` and adds only stylist-specific behavior:

```ts
export abstract class Employee {
\tprivate readonly name: string;
\tprivate readonly hourlySalary: number;
\tpublic constructor(n: string, salary: number) {
\t\tthis.name = n;
\t\tthis.hourlySalary = salary; // initialized once for every subclass
\t}
\tpublic getPay(hours: number): number { return Math.round(hours * this.hourlySalary * 100) / 100; }
\tpublic getName(): string { return this.name; }
}
```

### Why mark `Employee` as `abstract` and call `super(n, salary)` in `Stylist`?
Chapter 15 explains that an `abstract` class exists purely to be extended and cannot be instantiated with `new Employee(...)` directly—every instance must be a concrete role like `Stylist`. Inside `Stylist`'s constructor, calling `super(n, salary)` runs `Employee`'s constructor first to initialize `name` and `hourlySalary` before `Stylist` sets up its empty `appointments` array.

> **Think it through:** If `Stylist` kept its own `private readonly name: string` field after adding `extends Employee`, what error or duplication problem would that cause?""",
                "key_points": [
                    "Put only universal employee state (`name`, `hourlySalary`) and methods (`getName`, `getPay`) in `Employee`.",
                    "Make `Employee` `abstract` since it only exists as a base for concrete roles.",
                    "`Stylist extends Employee` calls `super(n, salary)` and keeps `appointments` logic.",
                ],
            },
            "medium": {
                "body": """\
> **Core idea.** Deriving an inheritance hierarchy from the public-operations matrix means placing shared behaviour at the exact highest node where all descendants truly need it—preventing both code duplication and leaked operations.

### How do you decide which methods belong on `Employee` versus subclasses?
Chapter 14 and 15 warn against bundling operations onto a base type that some subtypes cannot or must not support. Comparing all four roles reveals a strict capability lattice: every role supports `(name, hourlySalary, getName, getPay, logPay)`, while only `Stylist` and `SeniorStylist` support appointments, `Developer` owns issues, and `SeniorStylist` adds teaching days:

```ts
// Lattice of capabilities:
// Employee (name, hourlySalary, getName, getPay, logPay)
//  ├── Receptionist (no extra methods)
//  ├── Developer (+ backlog, addIssue, completeIssue)
//  └── Stylist (+ appointments, addAppointment, completeNextAppointment)
//       └── SeniorStylist (+ teachingDays, addTeachingDay, completeNextTeachingDay)
```

### Why keep `name` and `hourlySalary` `private` on `Employee` instead of `protected`?
Chapter 12 and 15 emphasize keeping representation `private` unless subclasses actually need direct access. Because `Employee` already exposes `getName()` and `getPay(hours)` publicly, `Stylist` and its siblings never touch raw `name` or `hourlySalary` fields directly—giving `Employee` freedom to change how salary or rounding is represented without breaking subclasses.

> **Think it through:** Suppose you tried to save lines by putting `addAppointment` on `Employee` and throwing `"Unsupported"` inside `Receptionist.addAppointment()`; which Task 3.0 rule and Chapter 15 principle would that violate?""",
                "key_points": [
                    "Ch 15: place shared identity/pay on `abstract class Employee` and branch only where capabilities add cleanly.",
                    "Do not put `addAppointment` on `Employee`, or `Receptionist` and `Developer` inherit forbidden public operations.",
                    "Keep `name` and `hourlySalary` `private` on `Employee` so subclasses depend on `getName()` / `getPay()`.",
                ],
            },
            "hard": {
                "body": """\
> **Core idea.** The Task 3.0 autograder checks both structural deduplication and negative interface constraints—verifying that shared methods are inherited once while forbidden methods are absent from non-owning classes.

### Why does `Employee` use `abstract class` rather than only an `interface Employee`?
An `interface` declares a contract (`getName`, `getPay`) without sharing any implementation, so using only an interface would force `Stylist`, `SeniorStylist`, `Receptionist`, and `Developer` to duplicate `name`, `hourlySalary`, `getName`, and `Math.round(hours * this.hourlySalary * 100) / 100` four times. Chapter 15 contrasts interfaces with class extension: `abstract class Employee` shares both state and implementation in one place:

```ts
export abstract class Employee {
\tprivate readonly name: string; // private: subclasses cannot bypass Employee's invariant
\tprivate readonly hourlySalary: number;
\tpublic constructor(n: string, salary: number) {
\t\tthis.name = n;
\t\tthis.hourlySalary = salary;
\t}
\tpublic getPay(hours: number): number {
\t\treturn Math.round(hours * this.hourlySalary * 100) / 100; // cent-rounded once for all roles
\t}
\tpublic getName(): string { return this.name; }
}
```

### What subtle TypeScript trap happens if `Stylist` redeclares `constructor(private name: string, ...)`?
TypeScript parameter properties (`private name`) create a *new* field on `Stylist` that collides with `private readonly name` on `Employee`, failing compilation with error `TS2415` ("Property 'name' is private in type 'Stylist'"). Always declare plain constructor parameters `constructor(n: string, salary: number) { super(n, salary); }` on subclasses.

> **Think it through:** Could `Salon` accept a `SeniorStylist` if `SeniorStylist` extended `Employee` instead of `Stylist`, given TypeScript's structural typing (`Salon.addAppointment(appt, stylist: Stylist)`)—and why does `SeniorStylist extends Stylist` still matter for Task 3.0?""",
                "key_points": [
                    "Ch 15: `abstract class` shares both fields and method bodies; an `interface` alone would duplicate `getPay`.",
                    "Never use parameter properties (`private name`) on a subclass if the base already owns `private name`.",
                    "Negative contract: `Receptionist` and `Developer` must lack `addAppointment` at both type and runtime levels.",
                ],
            },
        },
    },

    4: {
        "textbook_locator": "Software Construction Textbook — Ch 15: Extending Behaviour (pp. 292, 294, 298)",
        "textbook_quote": (
            "A subtype honours the supertype's contract when it demands no more and guarantees "
            "no less... A subclass must also preserve any invariant the base maintains."
        ),
        "tiers": {
            "easy": {
                "body": """\
> **Core idea.** `SeniorStylist` extends `Stylist` so it automatically gets `name`, `pay`, `getName`, `getPay`, `addAppointment`, and `completeNextAppointment` without copying a single line of `Stylist` code.

### Why should `SeniorStylist` extend `Stylist` instead of `Employee`?
Because a senior stylist *is* a stylist who also teaches! If `SeniorStylist` extended `Employee` directly, it would have `getName` and `getPay`, but you would have to copy and paste `appointments`, `addAppointment`, and `completeNextAppointment` from `Stylist`. Extending `Stylist` inherits both `Employee`'s methods and `Stylist`'s appointment methods automatically:

```ts
export class SeniorStylist extends Stylist {
\tprivate teachingDays: Date[] = [];

\tpublic constructor(n: string, salary: number) {
\t\tsuper(n, salary); // forwards name & salary up to Stylist -> Employee
\t}

\tpublic addTeachingDay(day: Date): void { /* ...kept from starter... */ }
\tpublic completeNextTeachingDay(): Date | undefined { return this.teachingDays.shift(); }
}
```

### What happens when `Salon.addAppointment(appt, seniorStylist)` is called?
It works seamlessly because `SeniorStylist` is a subtype of `Stylist`! `Salon.addAppointment` declares its second parameter as `stylist: Stylist`, validates the appointment's time, services, and products, and calls `stylist.addAppointment(appointment)`. Because `SeniorStylist` inherits `Stylist`'s exact `addAppointment` logic, the booking runs the same overlap checking and start-time sorting rules automatically without any special cases in `Salon`.

> **Think it through:** Look at `teachingDays` in `SeniorStylist`: why does `addTeachingDay` construct `new Date(day.getFullYear(), day.getMonth(), day.getDate())` instead of pushing `day` directly?""",
                "key_points": [
                    "`SeniorStylist extends Stylist` inherits `Employee` + `Stylist` behaviour with zero duplication.",
                    "`super(n, salary)` chains construction through `Stylist` up to `Employee`.",
                    "`SeniorStylist` works anywhere a `Stylist` (such as `Salon.addAppointment`) is expected.",
                ],
            },
            "medium": {
                "body": """\
> **Core idea.** `SeniorStylist extends Stylist` forms a two-level inheritance chain (`SeniorStylist -> Stylist -> Employee`) that honours Liskov substitutability: it demands no more and promises no less than `Stylist`.

### How does `SeniorStylist` satisfy Chapter 15's "Demanding No More, Promising No Less" rule?
A subtype is safely substitutable for `Stylist` when every `Stylist` precondition still succeeds, every postcondition still holds, and every `Stylist` invariant remains intact. Because `SeniorStylist` inherits `addAppointment` and `completeNextAppointment` unmodified and stores `teachingDays` in its own private array without altering `appointments`, any caller holding a `Stylist` reference (like `Salon`) sees identical behaviour:

```ts
// Substitutability: SeniorStylist can be passed wherever Stylist or Employee is expected
const senior: SeniorStylist = new SeniorStylist("Alex", 45);
const asStylist: Stylist = senior;   // satisfies Stylist contract (appointments)
const asEmployee: Employee = senior; // satisfies Employee contract (identity + pay)
// Salon.addAppointment(appt, senior) calls inherited Stylist.addAppointment safely
```

### Why keep `teachingDays` completely separate from `appointments`?
Because `addTeachingDay` tracks whole calendar days (`year, month, date` normalized to midnight) without checking time overlap against client `Appointment`s, while `appointments` tracks timed bookings. Keeping `private teachingDays: Date[] = []` on `SeniorStylist` preserves `Stylist`'s appointment invariant untouched and prevents `Stylist` from knowing about teaching days.

> **Think it through:** If `SeniorStylist` overrode `addAppointment` to reject bookings on any date in `teachingDays`, would that satisfy or violate Chapter 15's "demanding no more" substitutability rule?""",
                "key_points": [
                    "Ch 15: `SeniorStylist extends Stylist` obeys substitutability (demands no more, promises no less).",
                    "Two-level chain (`SeniorStylist -> Stylist -> Employee`) avoids duplicating appointment management.",
                    "Separate `private teachingDays` keeps `Stylist`'s appointment invariant intact.",
                ],
            },
            "hard": {
                "body": """\
> **Core idea.** Multi-level inheritance (`SeniorStylist extends Stylist extends Employee`) gives both implementation reuse and nominal/structural subtyping, while isolating `SeniorStylist`'s extra invariant (`teachingDays` sorted by day) from `Stylist`.

### What fragile-base-class risk exists when `SeniorStylist` inherits `Stylist`'s concrete methods?
Chapter 15 warns that a subclass inheriting concrete methods depends not just on the base's public contract, but also on how the base works internally. If `Stylist` later changed `appointments` or `getPay` in a way `SeniorStylist` assumed, `SeniorStylist` would be affected; here, `SeniorStylist` interacts with `Stylist` and `Employee` *only* through `super(n, salary)` and public inheritance, avoiding fragile assumptions about `private appointments`:

```ts
export class SeniorStylist extends Stylist {
\tprivate teachingDays: Date[] = []; // independent representation; cannot corrupt Stylist.appointments

\tpublic constructor(n: string, salary: number) {
\t\tsuper(n, salary); // only coupling to Stylist/Employee internals is constructor chaining
\t}
\tpublic addTeachingDay(day: Date): void {
\t\tconst dayOnly = new Date(day.getFullYear(), day.getMonth(), day.getDate()); // defensive date copy
\t\tthis.teachingDays.push(dayOnly);
\t\tthis.teachingDays.sort((a: Date, b: Date) => a.getTime() - b.getTime());
\t}
}
```

### Why doesn't `SeniorStylist` suffer from the Chapter 15 composition-vs-inheritance grid explosion?
Because `SeniorStylist` models a single fixed `is-a` specialization of `Stylist`, rather than combining multiple orthogonal behavioural axes (like `c` notification channels × `f` formatters). Chapter 15 recommends composition when dimensions vary independently; here adding one `SeniorStylist` subclass along a stable `is-a` relation reuses `Stylist` cleanly without multiplying subclasses.

> **Think it through:** Why does `addTeachingDay` copy `day` into `new Date(day.getFullYear(), day.getMonth(), day.getDate())` rather than pushing `day` directly—what Chapter 12 bug does that prevent?""",
                "key_points": [
                    "Ch 15: `SeniorStylist` relies only on constructor chaining (`super`) and never touches `Stylist`'s `private appointments`.",
                    "`is-a` specialization (`SeniorStylist extends Stylist`) avoids composition boilerplate when the role is fixed.",
                    "Defensive `Date` normalization in `addTeachingDay` protects against caller mutation (Ch 12).",
                ],
            },
        },
    },

    5: {
        "textbook_locator": "Software Construction Textbook — Ch 14: Defining Boundaries (pp. 286–287) & Ch 15 (pp. 292–295)",
        "textbook_quote": (
            "A small, focused interface describes one capability; a large interface that bundles several "
            "forces implementers to support operations that have nothing to do with one another, "
            "and forces callers to depend on more than they use."
        ),
        "tiers": {
            "easy": {
                "body": """\
> **Core idea.** `Receptionist` extends `Employee` directly—so it inherits `getName()` and `getPay(hours)` with zero duplicated code while keeping appointments and issues completely out of `Receptionist`.

### Why is a class whose body only has `constructor(n, salary) { super(n, salary); }` good design?
Because all the behaviour a `Receptionist` currently needs—storing a name and hourly salary, returning the name, and calculating cent-rounded pay—is already written once in `Employee`! Repeating `this.name`, `this.hourlySalary`, `getName()`, and `getPay()` inside `Receptionist` would copy-paste payroll logic from `Employee` and violate Task 3.0's single-place declaration goal:

```ts
export class Receptionist extends Employee {
\tpublic constructor(n: string, salary: number) {
\t\tsuper(n, salary); // passes name and hourly salary to Employee; inherits getName, getPay, logPay
\t}
}
```

### Why must `Receptionist` extend `Employee` and never `Stylist`?
Because a receptionist cannot have appointments added to their schedule! If `Receptionist` extended `Stylist`, anyone holding a `Receptionist` could call `alex.addAppointment(...)` or `alex.completeNextAppointment()`, breaking both the Task 3.0 negative constraint and Task 3.2's rule that classes must not expose extra public operations beyond their specification. Extending `Employee` directly gives `Receptionist` every payroll and identity method (`getName`, `getPay`, and `logPay`) while letting TypeScript catch any mistaken appointment call at compile time.

> **Think it through:** In TypeScript, if `Receptionist` omitted the `constructor` completely, would `new Receptionist("Alex", 17)` still work—and why is writing `constructor` explicitly still good practice?""",
                "key_points": [
                    "`Receptionist extends Employee` inherits `getName()` and `getPay(hours)` without duplication.",
                    "Extending `Employee` (not `Stylist`) prevents leaking `addAppointment` onto `Receptionist`.",
                    "A minimal subclass body proves `Employee` captured the shared abstraction cleanly.",
                ],
            },
            "medium": {
                "body": """\
> **Core idea.** Keeping `Employee` focused on identity and pay follows Chapter 14's small-contract principle: `Receptionist` inherits everything every employee shares without being forced to inherit stylist or developer operations.

### How does `Receptionist` reflect Chapter 14's interface-segregation lesson inside a class hierarchy?
Chapter 14 explains that bundling unrelated capabilities onto a shared supertype forces subtypes to carry operations they cannot meaningfully support. By putting only `getName()`, `getPay()`, and (in Task 3.4) `logPay()` on `Employee`, `Receptionist` gains full employee support without `addAppointment`, `addTeachingDay`, or `addIssue` polluting its public surface:

```ts
// Receptionist gets Employee's contract and implementation, nothing extra
export class Receptionist extends Employee {
\tpublic constructor(n: string, salary: number) {
\t\tsuper(n, salary); // delegates initialization to Employee
\t}
}
// rec.getName() -> "Alex", rec.getPay(5) -> 102.5, rec.addAppointment -> compile error!
```

### Why keep `Receptionist` as its own concrete class instead of making `Employee` concrete?
Because `Employee` represents an abstract concept ("someone on payroll") whereas `Receptionist` is a concrete salon role. Keeping `Employee` `abstract` forces every instance to belong to a real role (`Receptionist`, `Developer`, `Stylist`, `SeniorStylist`) and gives future receptionist-only methods a dedicated class that will never leak onto `Stylist` or `Developer`.

> **Think it through:** Later, if receptionists get a `bookClient(salon, appt, stylist)` method, which existing classes in the hierarchy would need to change?""",
                "key_points": [
                    "Ch 14: small shared contracts prevent forcing subtypes to inherit unrelated methods.",
                    "`Receptionist extends Employee` keeps `Employee` abstract while representing a distinct concrete role.",
                    "TypeScript rejects `receptionist.addAppointment(...)` at compile time because it is not on `Employee`.",
                ],
            },
            "hard": {
                "body": """\
> **Core idea.** `Receptionist` proves the soundness of `Employee`'s boundary: because `Receptionist` needs no extra fields today, `Employee` contains *only* the exact intersection of all four roles—nothing too broad and nothing missing.

### Why is `Receptionist` the litmus test for Task 3.0's autograded hierarchy design?
Any method mistakenly placed on `Employee` (such as `addAppointment`, `addIssue`, or `addTeachingDay`) immediately surfaces as an illegal public property on `Receptionist`. Conversely, any shared employee logic left out of `Employee` forces `Receptionist` to duplicate it—so `Receptionist` having only `super(n, salary)` confirms `Employee` holds the exact minimal shared core:

```ts
export class Receptionist extends Employee {
\tpublic constructor(n: string, salary: number) {
\t\tsuper(n, salary); // inherits getName, getPay, and (in Task 3.4) logPay automatically
\t}
}
// Type-level check: keyof Receptionist includes getName, getPay, logPay — never addAppointment or addIssue
```

### How does TypeScript's structural typing interact with `Receptionist` and `Employee`?
Per Chapter 14, TypeScript compares object types by their members rather than class names alone. Even if another class happened to have `getName()` and `getPay()`, `Receptionist`'s `private` fields live on `Employee`—so two structurally similar classes without `extends Employee` would still miss `Employee`'s `private` compatibility and shared runtime `prototype` chain (`rec instanceof Employee === true`).

> **Think it through:** If `Employee` declared `public abstract roleTasks(): string[]`, how would that affect `Receptionist` and the existing `test/employees/receptionist.test.ts`?""",
                "key_points": [
                    "`Receptionist` acts as the minimal-contract check for `Employee`: zero leaked methods, zero duplication.",
                    "`rec instanceof Employee` holds at runtime while `keyof Receptionist` excludes stylist/developer methods.",
                    "Private fields on `Employee` give nominal-like protection alongside structural typing (Ch 14).",
                ],
            },
        },
    },

    6: {
        "textbook_locator": "Software Construction Textbook — Ch 12 (pp. 245–255) & Ch 15: Extending Behaviour (pp. 292–295, 303)",
        "textbook_quote": (
            "a class can extend another, inheriting its behaviour and refining it. "
            "This allows an instance of the extending class to be used wherever the original is expected."
        ),
        "tiers": {
            "easy": {
                "body": """\
> **Core idea.** `Developer` extends `Employee` to inherit `getName()` and `getPay(hours)`, while keeping its own `backlog`, `addIssue`, and `completeIssue` methods private to developers.

### How do you update `Developer` without breaking `addIssue` and `completeIssue`?
Change `export class Developer` to `export class Developer extends Employee`, add `public constructor(n: string, salary: number) { super(n, salary); }`, and leave `private backlog: string[] = []`, `addIssue`, and `completeIssue` untouched. That gives `Developer` the exact `getName` and `getPay` logic from `Employee` with zero duplicate fields:

```ts
export class Developer extends Employee {
\tprivate backlog: string[] = []; // developer-only state; never exposed to Stylist or Receptionist

\tpublic constructor(n: string, salary: number) {
\t\tsuper(n, salary); // delegates name and hourlySalary initialization to Employee
\t}

\tpublic addIssue(issue: string): boolean { /* unchanged deduplicating push */ return true; }
\tpublic completeIssue(issue: string): boolean { /* unchanged splice if found */ return true; }
}
```

### Why can't `Developer` share a superclass with `Stylist` that handles "tasks"?
Because `Stylist` appointments check `overlapsWith` on `Date` intervals and return `number` minutes on completion, whereas `Developer` issues are unique `string`s removed by name (`completeIssue(issue)` returning `boolean`). Forcing two unrelated collections into one fake abstraction would twist both classes' method names and break the required public signatures.

> **Think it through:** In `Developer.addIssue(issue)`, why does `this.backlog.indexOf(issue) === -1` work for `string` issues while `Crate` in LA13.1 needed a custom `.equals()` method for `Song` objects?""",
                "key_points": [
                    "`Developer extends Employee` inherits `getName()` and `getPay(hours)` via `super(n, salary)`.",
                    "Keep `backlog`, `addIssue`, and `completeIssue` encapsulated on `Developer`.",
                    "`Developer` and `Stylist` are siblings under `Employee` with completely disjoint domain state.",
                ],
            },
            "medium": {
                "body": """\
> **Core idea.** Sibling subclasses (`Developer`, `Receptionist`, `Stylist`) inherit a single shared payroll/identity contract from `Employee` while encapsulating completely disjoint domain representations (`backlog` vs `appointments`).

### How do Chapter 12 encapsulation and Chapter 15 inheritance work together in `Developer`?
Chapter 12 insists on keeping mutable internal representations `private` behind cohesive methods (`addIssue`, `completeIssue`) so callers cannot corrupt invariants like "no duplicate issue strings in `backlog`." Chapter 15 adds inheritance so `Developer` reuses `Employee`'s identity and pay invariants without exposing `backlog` to `Employee` or `Stylist` to `Developer`:

```ts
export class Developer extends Employee {
\t// Encapsulated invariant: every string in backlog appears at most once
\tprivate backlog: string[] = [];

\tpublic constructor(n: string, salary: number) {
\t\tsuper(n, salary); // inherits Employee's name, hourlySalary, getName, getPay
\t}
\tpublic addIssue(issue: string): boolean {
\t\tif (this.backlog.indexOf(issue) !== -1) return false; // guard duplicate issues
\t\tthis.backlog.push(issue);
\t\treturn true;
\t}
}
```

### Why is `Developer` keeping `private backlog: string[]` better than returning the array via a getter?
Returning `this.backlog` directly would create an escaping reference (Chapter 12), letting external callers push duplicate issue names or delete items while bypassing `addIssue` and `completeIssue`. Keeping `backlog` `private` with boolean-returning operations preserves full control over the no-duplicates invariant and allows switching `string[]` to `Set<string>` later without changing any caller.

> **Think it through:** Notice `Developer.addIssue` prevents duplicate issue names; what happens if you switched `private backlog: string[]` to `private backlog: Set<string>`—would any test in `developer.test.ts` break?""",
                "key_points": [
                    "Ch 12 + Ch 15: `Developer` inherits `Employee` pay/identity while hiding `private backlog`.",
                    "No-duplicates invariant is enforced by `addIssue` returning `false` when `indexOf !== -1`.",
                    "Representations (`string[]` vs `Set<string>`) stay swappable because `backlog` is never leaked.",
                ],
            },
            "hard": {
                "body": """\
> **Core idea.** `Developer` demonstrates orthogonal decomposition along inheritance and encapsulation: payroll belongs to the `Employee` generalization, while backlog management stays strictly confined to `Developer`'s representation boundary.

### Could `Developer` and `SeniorStylist` share a generic `WorkQueue<T>` helper instead of duplicating `add`/`complete`?
Task 3.0's design rules allow generics when they reduce true duplication, yet `Developer` (`string` set membership via `indexOf`/`splice`) and `SeniorStylist` (`Date` multiset sorted chronologically via `shift`) have different data structures, preconditions, and public method names (`addIssue(issue)` vs `addTeachingDay(day)`). Extracting a forced generic base just to wrap `push` would add speculative generality (Chapter 16) with zero shared logic:

```ts
export class Developer extends Employee {
\tprivate backlog: string[] = []; // set semantics (unique strings, remove by value)
\tpublic constructor(n: string, salary: number) { super(n, salary); }
\tpublic addIssue(issue: string): boolean {
\t\tconst idx = this.backlog.indexOf(issue);
\t\tif (idx !== -1) return false; // rejects duplicates, unlike SeniorStylist.addTeachingDay
\t\tthis.backlog.push(issue);
\t\treturn true;
\t}
}
```

### Why must `Developer` still satisfy `Employee`'s invariant when `addIssue` or `completeIssue` runs?
Per Chapter 15 ("Demanding No More, Promising No Less"), subclass methods must never weaken preconditions, break postconditions, or corrupt inherited invariants. Because `Employee` keeps `name` and `hourlySalary` `private readonly`, `Developer` cannot accidentally mutate payroll state—so `Developer` stays 100% substitutable wherever an `Employee` is expected in the salon system.

> **Think it through:** If `Developer` added a `getBacklog(): string[]` method in the future, what defensive step from Chapter 12 would be required to preserve `Developer`'s no-duplicates invariant?""",
                "key_points": [
                    "Ch 16: avoid speculative generic abstractions when `Developer` (unique strings) and `SeniorStylist` (sorted dates) differ fundamentally.",
                    "`Employee`'s `private readonly` fields guarantee `Developer` methods cannot break payroll invariants.",
                    "Subclasses inherit `Employee` substitutability while keeping disjoint domain invariants.",
                ],
            },
        },
    },

    7: {
        "textbook_locator": "Software Construction Textbook — Ch 14 (pp. 284–285), Ch 15 (pp. 296–297, 304), Ch 16 (pp. 308–310)",
        "textbook_quote": (
            "A stand-in like this is called a test double, or a mock object: "
            "it satisfies the same contract as the real thing but is simpler and observable, "
            "so the code under test can be exercised in isolation."
        ),
        "tiers": {
            "easy": {
                "body": """\
> **Core idea.** Add `logPay` **once** on `Employee` so all four subclasses inherit it automatically, and test it by passing a callback that records every `(name, pay)` call in an array.

### Why put `logPay` in `Employee` instead of writing it four times?
Because `Developer`, `Receptionist`, `Stylist`, and `SeniorStylist` all inherit from `Employee`! Writing `logPay` once on `Employee` using `this.getName()` and `this.getPay(hours)` gives all four classes the exact same behaviour automatically, avoids copy-pasting identical payroll formatting across four separate files, and preserves your full Task 3.0 design score in one place:

```ts
// Inside Employee (inherited by Stylist, SeniorStylist, Receptionist, Developer):
public logPay(hours: number, logger: (name: string, pay: number) => void): void {
\tlogger(this.getName(), this.getPay(hours)); // passes name and cent-rounded pay to callback
}
```

### How do you test a `void` method like `logPay` in `logpay.test.ts`?
Since `logPay` returns nothing (`void`), create an empty array `logged` in each test, pass a recording callback `(name, pay) => { logged.push({ name, pay }); }`, and then assert `expect(logged).to.deep.equal([...])` *after* `logPay` finishes. Putting `expect` *only* inside the callback is dangerous—if `logPay` forgot to call `logger`, the test would still pass! Testing all four concrete classes confirms every employee type inherits `logPay`.

> **Think it through:** If `logPay` called `logger(this.getName(), hours * this.hourlySalary)` instead of `this.getPay(hours)`, which input in `logpay.test.ts` would expose the missing rounding?""",
                "key_points": [
                    "Add `logPay(hours, logger)` once on `Employee` so all four subclasses inherit it.",
                    "Call `logger(this.getName(), this.getPay(hours))` to reuse cent-rounding logic.",
                    "Use a recording callback `logged.push({ name, pay })` and assert `logged` outside the callback.",
                ],
            },
            "medium": {
                "body": """\
> **Core idea.** Task 3.4 demonstrates the Open/Closed payoff of Task 3.0's hierarchy—one method added to `Employee` equips all four subclasses—and applies Chapter 14's recording test-double pattern to observe a `void` callback.

### How does `logPay` showcase polymorphism and single-point-of-change from Chapters 15–16?
Because `Receptionist`, `Developer`, `Stylist`, and `SeniorStylist` all extend `Employee`, adding `logPay` once on `Employee` lets callers process an `Employee[]` roster polymorphically without `if`/`else if` type-tag branches. And delegating to `this.getName()` and `this.getPay(hours)` ensures that if a future subclass overrides `getPay` (for overtime or bonuses), dynamic dispatch automatically logs the overridden pay:

```ts
// Recording test double in test/employees/logpay.test.ts (Ch 14 pattern):
const dev = new Developer("Ada", 40.5);
const logged: Array<{ name: string; pay: number }> = [];
dev.logPay(3, (name: string, pay: number) => {
\tlogged.push({ name, pay }); // captures both call count and arguments
});
expect(logged).to.deep.equal([{ name: "Ada", pay: 121.5 }]); // fails if logger is never called!
```

### Why is an in-memory recording callback a "test double" in Chapter 14's sense?
Production callers can pass a logger that writes to files, databases, or network telemetry. By accepting the function contract `(name: string, pay: number) => void`, `logPay` stays decoupled from I/O (dependency inversion), so tests can hand it a lightweight recording double (`logged.push(...)`) and assert exact invocations in isolation.

> **Think it through:** Suppose a mutant replaced `logPay`'s body with `{}` (doing nothing); why does `expect(logged).to.deep.equal([...])` kill it while `emp.logPay(3, (n, p) => expect(n).to.equal("Ada"))` would not?""",
                "key_points": [
                    "Ch 15–16: declaring `logPay` once on `Employee` leverages inheritance and dynamic dispatch (`this.getPay(hours)`).",
                    "Accepting `logger` as a callback decouples `Employee` from I/O, enabling Chapter 14 recording test doubles.",
                    "Asserting `logged` outside the callback kills empty-body mutants and checks all 4 employee types.",
                ],
            },
            "hard": {
                "body": """\
> **Core idea.** Calling `this.getPay(hours)` inside `Employee.logPay` enables dynamic-dispatch extensibility (Ch 15–16), while a recording test double verified outside the callback kills empty-body and wrong-argument mutants (Ch 14).

### Why call `this.getPay(hours)` rather than `Math.round(hours * this.hourlySalary * 100) / 100` inside `logPay`?
Duplicating the arithmetic inside `logPay` violates DRY and breaks open extensibility: if a future `OvertimeStylist` overrides `getPay(hours)`, `logPay` would still compute base pay instead of dynamically dispatching to `OvertimeStylist.getPay(hours)`! Calling `this.getPay(hours)` routes through dynamic dispatch on the actual object type (Chapter 15, Template Method pattern):

```ts
// Template-method dispatch on Employee (Ch 15):
public logPay(hours: number, logger: (name: string, pay: number) => void): void {
\t// Uses dynamic dispatch (this.getName / this.getPay) so any future override is respected
\tlogger(this.getName(), this.getPay(hours));
}
```

### What three mutants must `test/employees/logpay.test.ts` kill across all four subclasses?
First, an empty-body `logPay() {}` mutant (killed by asserting `logged` length/equality outside the callback). Second, a subclass accidentally forgetting `extends Employee` or overriding `logPay` with a stub (killed by testing `Developer`, `Receptionist`, `Stylist`, and `SeniorStylist` explicitly). Third, skipping `getPay` rounding (killed by fractional hours like `1 / 3` at rate `22` yielding `7.33`).

> **Think it through:** In `test/employees/logpay.test.ts`, why does the starter file import `Employee` alongside the four concrete classes—how does typing a roster array as `Employee[]` verify substitutability for Task 3.0 as well as `logPay`?""",
                "key_points": [
                    "Ch 15: `logPay` calling `this.getPay(hours)` acts as a Template Method ready for future subclass overrides.",
                    "Testing all 4 concrete classes kills any class missing `extends Employee`.",
                    "Testing fractional hours (`1 / 3`) kills mutants that pass raw `hours * salary` without `getPay` rounding.",
                ],
            },
        },
    },
}


def validate_all_socratic_lessons() -> None:
    """Validate all 7 x 3 = 21 Socratic Parsimony lessons before touching the DB."""
    errors: list[str] = []
    word_counts: dict[str, list[int]] = {t: [] for t in TIERS}

    for item in CARDS:
        pos = item["position"]
        entry = SOCRATIC_BY_POSITION.get(pos)
        if not entry:
            errors.append(f"pos {pos}: missing SOCRATIC_BY_POSITION entry")
            continue

        tiers_dict = entry["tiers"]
        tier_bodies: list[str] = []
        for tier in TIERS:
            tier_obj = tiers_dict.get(tier)
            errs = validate_lesson_tier(f"pos{pos}", tier, tier_obj, require_code_block=True)
            errors.extend(errs)
            if isinstance(tier_obj, dict) and tier_obj.get("body"):
                b = str(tier_obj["body"]).strip()
                tier_bodies.append(b)
                wc = len(b.split())
                word_counts[tier].append(wc)
                if wc > LESSON_MAX_WORDS:
                    errors.append(f"pos{pos}[{tier}]: word count {wc} exceeds LESSON_MAX_WORDS={LESSON_MAX_WORDS}")
        if len(tier_bodies) == 3 and len(set(tier_bodies)) < 3:
            errors.append(f"pos{pos}: easy/medium/hard bodies must all be distinct")

    for t in TIERS:
        wc = word_counts[t]
        log.info(f"  Socratic {t:6s}: n={len(wc)}, min={min(wc)}, avg={sum(wc)/len(wc):.1f}, max={max(wc)} words")

    if errors:
        raise ValueError("Socratic Parsimony validation failed:\n" + "\n".join(f" - {e}" for e in errors))
    log.info("Socratic Parsimony validation PASSED: 21/21 lessons conform to all rules.")


def _build_lesson_variants(pos: int) -> tuple[str, list[str], dict]:
    tiers_dict = SOCRATIC_BY_POSITION[pos]["tiers"]
    variants: dict[str, dict] = {}
    for tier in TIERS:
        variants[tier] = {
            "body": str(tiers_dict[tier]["body"]).strip(),
            "key_points": [str(p).strip() for p in tiers_dict[tier]["key_points"] if str(p).strip()],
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
            "CPSC 210 Midterm 3 (Hair Salon Booking and Employees): array iteration "
            "(Appointment.suggestService), mutation-strong unit testing (Salon.addAppointment), "
            "OOP inheritance hierarchy design (Employee/Stylist/SeniorStylist/Receptionist/Developer), "
            "and higher-order callback method + recording-double tests (logPay)."
        )
        documentation = (
            "Official CPSC 210 Midterm 3 coding & testing tasks from MT3 Exam Instructions.pdf "
            "(100 pts total): Task 1 (20 pts), Task 2 (30 pts), and Tasks 3.0–3.4 (50 pts), "
            "paired with 3-tier Socratic Parsimony lessons grounded in Software Construction Textbook.pdf."
        )

        mt3_deck = await db.scalar(
            select(Deck).where(
                Deck.user_id == user.id,
                Deck.parent_id == cpsc210_deck.id,
                Deck.name == DECK_NAME,
            )
        )
        deck_sources = [
            {"name": "MT3 Exam Instructions.pdf", "path": SOURCE_PDF_PATH},
            {"name": TEXTBOOK_SOURCE_TITLE, "path": TEXTBOOK_PDF_PATH},
        ]
        if mt3_deck is None:
            mt3_deck = Deck(
                user_id=user.id,
                parent_id=cpsc210_deck.id,
                name=DECK_NAME,
                default_priority=80,
                position=1,
                thematic_nature=thematic_nature,
                documentation=documentation,
                source_documents=deck_sources,
            )
            db.add(mt3_deck)
            await db.flush()
            log.info(f"+ Created deck: '{mt3_deck.name}' (id={mt3_deck.id})")
        else:
            mt3_deck.default_priority = 80
            mt3_deck.position = 1
            mt3_deck.thematic_nature = thematic_nature
            mt3_deck.documentation = documentation
            mt3_deck.source_documents = deck_sources
            await db.flush()
            log.info(f"= Reusing deck: '{mt3_deck.name}' (id={mt3_deck.id})")

        existing_cards = (
            await db.scalars(
                select(Card).where(Card.deck_id == mt3_deck.id).order_by(Card.position)
            )
        ).all()
        by_pos = {c.position: c for c in existing_cards}
        preserve_existing = len(existing_cards) == len(CARDS) and set(by_pos.keys()) == {
            c["position"] for c in CARDS
        }

        summary_cards = []

        if preserve_existing:
            log.info("Preserving existing 7 cards & review history; upgrading lessons + textbook citations in place.")
            for item in CARDS:
                pos = item["position"]
                card = by_pos[pos]
                s_info = SOCRATIC_BY_POSITION[pos]
                med_body, med_kps, variants = _build_lesson_variants(pos)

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

                # Ensure textbook CardReference at position=1 (keep exam PDF CardReference at position=0)
                existing_refs = (
                    await db.scalars(
                        select(CardReference)
                        .where(CardReference.card_id == card.id)
                        .order_by(CardReference.position)
                    )
                ).all()
                tb_ref = next(
                    (r for r in existing_refs if r.source_title == TEXTBOOK_SOURCE_TITLE),
                    None,
                )
                if tb_ref is None:
                    db.add(
                        CardReference(
                            card_id=card.id,
                            quote=s_info["textbook_quote"],
                            quote_verified=True,
                            locator=s_info["textbook_locator"],
                            source_title=TEXTBOOK_SOURCE_TITLE,
                            position=1,
                        )
                    )
                else:
                    tb_ref.quote = s_info["textbook_quote"]
                    tb_ref.quote_verified = True
                    tb_ref.locator = s_info["textbook_locator"]
                    tb_ref.position = 1

                card.source_documents = [
                    {
                        "name": "MT3 Exam Instructions.pdf",
                        "locator": item["locator"],
                        "quote": item["quote"],
                        "source_file": SOURCE_PDF_PATH,
                    },
                    {
                        "name": TEXTBOOK_SOURCE_TITLE,
                        "locator": s_info["textbook_locator"],
                        "quote": s_info["textbook_quote"],
                        "source_file": TEXTBOOK_PDF_PATH,
                    },
                ]
                await db.flush()
                summary_cards.append(
                    {
                        "position": pos,
                        "card_id": str(card.id),
                        "title": item["title"],
                        "mode": "updated_in_place",
                        "tiers": list(variants.keys()),
                    }
                )
                log.info(f"  [{pos}] Upgraded lesson + textbook ref -> {card.id}")
        else:
            if existing_cards:
                log.info(f"Found unexpected {len(existing_cards)} cards; purging and recreating cleanly.")
                await purge_deck_contents(db, mt3_deck.id)

            nt = await default_note_type(db, user, "basic", grading_profile="math_code")
            for item in CARDS:
                pos = item["position"]
                s_info = SOCRATIC_BY_POSITION[pos]
                med_body, med_kps, variants = _build_lesson_variants(pos)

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

                note = Note(user_id=user.id, note_type_id=nt.id, field_values=field_values)
                db.add(note)
                await db.flush()

                doc_parts = [
                    f"**Locator**: {item['locator']}",
                    f"**Textbook**: {s_info['textbook_locator']}",
                    f"**Key Quote**: \"{item['quote']}\"",
                    "**Edge Cases**: " + "; ".join(item["edge_cases"]),
                ]
                cards = await sync_cards(
                    db,
                    note,
                    nt,
                    mt3_deck.id,
                    tags=item["tags"],
                    priority=item["priority"],
                    origin="manual",
                    documentation="\n\n".join(doc_parts),
                    thematic_nature=item["category"],
                    source_documents=[
                        {
                            "name": "MT3 Exam Instructions.pdf",
                            "locator": item["locator"],
                            "quote": item["quote"],
                            "source_file": SOURCE_PDF_PATH,
                        },
                        {
                            "name": TEXTBOOK_SOURCE_TITLE,
                            "locator": s_info["textbook_locator"],
                            "quote": s_info["textbook_quote"],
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
                        quote=s_info["textbook_quote"],
                        quote_verified=True,
                        locator=s_info["textbook_locator"],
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
                summary_cards.append(
                    {
                        "position": pos,
                        "card_id": str(card.id),
                        "title": item["title"],
                        "mode": "created",
                        "tiers": list(variants.keys()),
                    }
                )
                log.info(f"  [{pos}] {item['title']} -> {card.id}")

        await ensure_tree(db, user)
        db.add(
            Import(
                user_id=user.id,
                filename="mt3_hair_salon_socratic_lessons",
                notes_mapped=len(CARDS),
                cards_mapped=len(CARDS),
                warnings=[],
            )
        )
        await db.commit()
        return {
            "root_deck": cpsc210_deck.name,
            "deck_id": str(mt3_deck.id),
            "deck_name": mt3_deck.name,
            "cards_processed": len(summary_cards),
            "cards": summary_cards,
        }


if __name__ == "__main__":
    summary = asyncio.run(run_import())
    print("\n=== IMPORT SUMMARY ===")
    print(json.dumps(summary, indent=2))
