"""
Audit & Streamline Migration for 'SPAN 321 Exam 2 Tema 3' (Ars Memoriae).

Refactor summary (163 -> 82 active cards; 97 archived non-destructively; 16 new gap-fill cards):
- Deck 1: 1 · Práctica Midterm 2 · Examen 2014 (verbatim) -> 6 cards (100% KEEP, FSRS intact)
- Deck 2: 2 · Priority 1 ★ -> 6 cards (100% KEEP, FSRS intact)
- Deck 3: 3 · Práctica de ensayo (50%) -> 24 cards (10 REWRITE + 14 NEW; 2 archived)
    - 1 · Planes maestros de ensayo (6 cards)
    - 2 · Desarrollo por párrafos (bloques) (12 cards)
    - 3 · Expresión nivel 300: estructura, conectores y vocabulario (6 cards)
- Deck 4: 4 · Comparación: arte visigodo y musulmán (20%) -> 15 cards (5 REWRITE + 8 MERGE + 2 NEW; 38 archived)
    - 1 · Comparaciones con imágenes (6 cards, incl. PPT Slide 221)
    - 2 · Ejes comparativos, vocabulario y método (9 cards)
- Deck 5: 5 · Preguntas cortas (30%) -> 31 cards (5 KEEP + 3 REWRITE + 23 MERGE; 57 archived)
    - 1 · Introducción y bárbaros (6 cards)
    - 2 · Visigodos: historia y sociedad (8 cards)
    - 3 · Árabes: invasión y fases (9 cards)
    - 4 · Civilización árabe, literatura y religión (8 cards)
- Archive · SPAN 321 Tema 3 (Pruned) -> 97 suspended cards (non-destructive)

All kept/rewritten/merged cards are updated IN PLACE to preserve card_id, note_id, and FSRS history.
"""

from __future__ import annotations

import json
import sqlite3
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

LIVE_DB_PATH = Path(r"C:\Users\micha\Documents\antigravity\clever-rutherford\backend\dev.db")
USER_ID = "3e12b0d72e0e4d878e1b091bdaa3caa2"
BASIC_NOTE_TYPE_ID = "37f2bad06d094459907f7707d9ddd7b4"
ROOT_DECK_ID = "fe8e15f533ce4d22b52246899ae351bf"
ARCHIVE_DECK_NAME = "Archive · SPAN 321 Tema 3 (Pruned)"


def now_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")


def make_backup(db_path: Path) -> Path:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = db_path.parent / f"dev.db.backup_pre_refactor_{ts}"
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    dst = sqlite3.connect(str(backup_path))
    with dst:
        src.backup(dst)
    dst.close()
    src.close()
    return backup_path


def resolve_card_id(cur: sqlite3.Cursor, prefix: str) -> str:
    rows = cur.execute("SELECT id FROM cards WHERE id LIKE ?", (prefix + "%",)).fetchall()
    if len(rows) != 1:
        raise RuntimeError(f"Expected 1 card for prefix {prefix!r}, found {len(rows)}")
    return rows[0][0]


def get_or_create_deck(
    cur: sqlite3.Cursor,
    parent_id: str | None,
    name: str,
    position: int,
    default_priority: int,
) -> str:
    if parent_id is None:
        row = cur.execute(
            "SELECT id FROM decks WHERE user_id = ? AND parent_id IS NULL AND name = ?",
            (USER_ID, name),
        ).fetchone()
    else:
        row = cur.execute(
            "SELECT id FROM decks WHERE user_id = ? AND parent_id = ? AND name = ?",
            (USER_ID, parent_id, name),
        ).fetchone()
    if row:
        cur.execute(
            "UPDATE decks SET position = ?, default_priority = ? WHERE id = ?",
            (position, default_priority, row[0]),
        )
        return row[0]
    new_id = uuid.uuid4().hex
    cur.execute(
        """
        INSERT INTO decks (id, user_id, parent_id, name, default_priority, created_at, source_documents, position)
        VALUES (?, ?, ?, ?, ?, ?, '[]', ?)
        """,
        (new_id, USER_ID, parent_id, name, default_priority, now_str(), position),
    )
    return new_id


def update_card_in_place(
    cur: sqlite3.Cursor,
    card_prefix: str,
    target_deck_id: str,
    front: str | None = None,
    back: str | None = None,
    image: str | None = None,
    priority: int = 90,
    position: int = 0,
    tags: list[str] | None = None,
    keep_text: bool = False,
) -> str:
    card_id = resolve_card_id(cur, card_prefix)
    row = cur.execute("SELECT note_id, tags FROM cards WHERE id = ?", (card_id,)).fetchone()
    note_id, old_tags = row

    if not keep_text:
        old_fv_str = cur.execute("SELECT field_values FROM notes WHERE id = ?", (note_id,)).fetchone()[0]
        old_fv = json.loads(old_fv_str)
        fv = {"Front": front, "Back": back}
        if image is not None:
            fv["Image"] = image
        elif "Image" in old_fv:
            fv["Image"] = old_fv["Image"]
        cur.execute(
            "UPDATE notes SET note_type_id = ?, field_values = ? WHERE id = ?",
            (BASIC_NOTE_TYPE_ID, json.dumps(fv, ensure_ascii=False), note_id),
        )
        cur.execute("DELETE FROM grading_cache WHERE card_id = ?", (card_id,))

    new_tags_json = json.dumps(tags, ensure_ascii=False) if tags is not None else old_tags
    cur.execute(
        """
        UPDATE cards
        SET deck_id = ?, priority = ?, position = ?, suspended = 0, tags = ?
        WHERE id = ?
        """,
        (target_deck_id, priority, position, new_tags_json, card_id),
    )
    return card_id


def insert_new_card(
    cur: sqlite3.Cursor,
    target_deck_id: str,
    front: str,
    back: str,
    priority: int,
    position: int,
    tags: list[str],
    image: str | None = None,
) -> str:
    # Idempotency check: skip/update if same Front already exists in target_deck_id
    existing = cur.execute(
        """
        SELECT c.id, n.id FROM cards c
        JOIN notes n ON n.id = c.note_id
        WHERE c.deck_id = ?
        """,
        (target_deck_id,),
    ).fetchall()
    for cid, nid in existing:
        fv = json.loads(cur.execute("SELECT field_values FROM notes WHERE id = ?", (nid,)).fetchone()[0])
        if fv.get("Front") == front:
            new_fv = {"Front": front, "Back": back}
            if image:
                new_fv["Image"] = image
            cur.execute("UPDATE notes SET field_values = ? WHERE id = ?", (json.dumps(new_fv, ensure_ascii=False), nid))
            cur.execute(
                "UPDATE cards SET priority = ?, position = ?, suspended = 0, tags = ? WHERE id = ?",
                (priority, position, json.dumps(tags, ensure_ascii=False), cid),
            )
            return cid

    note_id = uuid.uuid4().hex
    card_id = uuid.uuid4().hex
    fv = {"Front": front, "Back": back}
    if image:
        fv["Image"] = image
    ts = now_str()
    cur.execute(
        """
        INSERT INTO notes (id, user_id, note_type_id, field_values, created_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (note_id, USER_ID, BASIC_NOTE_TYPE_ID, json.dumps(fv, ensure_ascii=False), ts),
    )
    cur.execute(
        """
        INSERT INTO cards (
            id, note_id, deck_id, template_slot, state, priority, origin,
            lapse_count, leech_flag, suspended, tags, active_weaknesses,
            weakness_history, source_documents, lexicon_glosses, position,
            is_schema_checkpoint
        )
        VALUES (?, ?, ?, 'default', 'new', ?, 'manual', 0, 0, 0, ?, '[]', '[]', '[]', '[]', ?, 0)
        """,
        (card_id, note_id, target_deck_id, priority, json.dumps(tags, ensure_ascii=False), position),
    )
    if image:
        orig_name = Path(image).name
        cur.execute(
            """
            INSERT INTO media_assets (id, note_id, kind, storage_path, original_name)
            VALUES (?, ?, 'image', ?, ?)
            """,
            (uuid.uuid4().hex, note_id, image, orig_name),
        )
    return card_id


# ==============================================================================
# CONTENT DEFINITIONS (100% PPT-grounded, Exam II Guide aligned, Nivel 300)
# ==============================================================================

DECK3_ESSAY_PLANS = [
    (
        "3acd263e",  # #014 (REVIEWED - FSRS intact)
        "ENSAYO MAESTRO 1 (Modelo 2014 · 50%): Desarrolla la historia y civilización de la Hispania visigoda (origen, relación con Roma y otros bárbaros, fases, líderes, sistema político-social e Iglesia; sin arte).",
        """• Introducción breve: Del siglo V (414) al VIII (derrota de don Rodrigo ante los árabes), los visigodos representan en Hispania un proceso similar al de otras naciones europeas y la continuación de la cultura romana.
• Párrafo 1 — Origen, relación con Roma y otros bárbaros: Los godos eran germanos (ostrogodos y visigodos) y federados de Roma en la defensa de sus fronteras. Empujados por los hunos en el s. IV, emigran al Oeste y adoptan el cristianismo arriano (oriental). En el s. V se asientan en la Galia y la Tarraconense como aliados de Roma (Ataúlfo). En Hispania (invasión de 409; visigodos en la Meseta central en 416) conviven con suevos (Galicia, anexionados en el s. VI), vándalos (sur, destructores, marchan a África) y alanos (centro/sureste, marchan a África).
• Párrafo 2 — Fases 1 y 2: Dependencia de Roma (s. V) y hegemonía visigoda (ss. V–VI). No buscan la asimilación: mantienen una sociedad doble con sistemas jurídicos distintos, controlando el gobierno, las propiedades territoriales y los funcionarios civiles y eclesiásticos. Capitales: Tolosa (Francia) y Toledo (s. VI).
• Párrafo 3 — Fase 3 (Asimilación, ss. VI–VII) y líderes: Leovigildo vence a los suevos e intenta unificar visigodos e hispanorromanos imponiendo el arrianismo, sin éxito. Recaredo se convierte al catolicismo (victoria de la religión mayoritaria hispanorromana), lo que impulsa el elemento hispanorromano (más culto) y la colaboración política con la Iglesia (Concilios). En el s. VII, el Liber Judiciorum logra la unificación legal (mismas leyes para todos), fundamental para la unidad nacional.
• Párrafo 4 — Sistema político, social y administrativo: Solo cambiaron las estructuras políticas; se mantuvo la estructura social y económica hispanorromana (con matices), porque ya estaban muy romanizados. Monarquía electiva (votan los visigodos y luego también los obispos hispanorromanos) y absoluta, pero asistida por el aula regia (nobles + obispos) y los Concilios (rey, nobles y obispos para asuntos nacionales y religiosos).
• Párrafo 5 — La Iglesia y otras religiones: La Iglesia (de estructura jerárquica romana; destaca el obispo San Isidoro de Sevilla) representó a los hispanorromanos y la herencia romana, facilitando la asimilación de lengua, religión y cultura. En contraste, los judíos (minoría rica y activa) sufrieron una dura persecución en el periodo visigodo cristiano, por lo que apoyaron la invasión árabe.
• Conclusión: Aunque la Hispania visigoda alcanzó la unidad religiosa y jurídica, las luchas civiles por el trono (hijos de Witiza frente a don Rodrigo) provocaron en 711 la entrada de Tarik y la conquista árabe.""",
        ["tema3", "ensayo", "parte2", "visigodos", "plan-maestro", "examen-2014"],
    ),
    (
        "5b51cd34",  # #015 (REVIEWED - FSRS intact)
        "ENSAYO MAESTRO 2 (50%): Explica el proceso de unificación política, religiosa, jurídica y cultural entre visigodos e hispanorromanos (de la sociedad doble a la unidad nacional).",
        """• Introducción breve: Tras asentarse en Hispania en el siglo V, los visigodos pasaron gradualmente de una sociedad dual y separada a una integración hispanovisigoda que sentó las bases de la unidad nacional.
• Párrafo 1 — Punto de partida (Fases 1 y 2): Durante la dependencia de Roma (s. V) y la hegemonía visigoda (ss. V–VI), con capitales en Tolosa y luego Toledo (s. VI), los visigodos no buscaron la asimilación. Persistió una sociedad doble con intereses y sistemas jurídicos distintos, aunque ya estaban muy romanizados y mantuvieron la estructura social y económica hispanorromana (cambiando solo las estructuras políticas).
• Párrafo 2 — El intento fallido de Leovigildo: Leovigildo buscó la unidad territorial venciendo a los suevos y quiso unificar a visigodos e hispanorromanos imponiendo el arrianismo (cristianismo oriental adoptado en el s. IV), pero fracasó porque la mayoría hispanorromana era católica.
• Párrafo 3 — La conversión de Recaredo (unificación religiosa): Recaredo se convierte al catolicismo, lo que representa la victoria de la religión mayoritaria hispanorromana. Sus consecuencias decisivas fueron el impulso del elemento hispanorromano (más culto) y la colaboración política estable con la Iglesia.
• Párrafo 4 — Unificación jurídica (Liber Judiciorum, s. VII): El Libro de las leyes estableció las mismas leyes para todas las personas del reino (visigodos e hispanorromanos), superando definitivamente la sociedad doble y resultando fundamental para la unidad nacional.
• Párrafo 5 — Instituciones y papel mediador de la Iglesia: Con la cristianización, los obispos influyeron cada vez más en la monarquía electiva (llegando a votar al rey), en el aula regia y en los Concilios (asambleas de rey, nobles y obispos). Con su estructura jerárquica romana y figuras como San Isidoro de Sevilla, la Iglesia facilitó que los visigodos asimilaran la lengua, la religión y la cultura hispanorromanas.
• Conclusión: La integración hispanovisigoda triunfó gracias a la convergencia religiosa, legal y cultural, aunque la exclusión de los judíos y las luchas civiles sucesorias acabaron debilitando el reino ante la invasión de 711.""",
        ["tema3", "ensayo", "parte2", "visigodos", "plan-maestro"],
    ),
    (
        "e7a4d17f",  # #018
        "ENSAYO MAESTRO 3 (50%): Explica la invasión árabe de 711 y desarrolla las seis fases políticas del dominio musulmán en la Península Ibérica (711–1492).",
        """• Introducción breve: La presencia musulmana en Hispania (711–1492) diferenció profundamente la Edad Media española de la europea, dividiendo la Península en una zona musulmana y otra cristiana en proporciones cambiantes (predominio árabe ss. VIII–X [13 generaciones]; predominio cristiano ss. X–XIV).
• Párrafo 1 — Los árabes y la invasión de 711: Tribus guerreras unidas bajo el Islam (Mahoma) que aprovecharon la rivalidad entre Persia y Bizancio (capitales: Damasco y Bagdad). En 711 invaden Hispania árabes y bereberes en plena guerra civil visigoda (hijos de Witiza frente a don Rodrigo). No fue planeada, sino fruto de la alianza con los hijos de Witiza; la conquista duró pocos meses y no pudieron pasar de Francia.
• Párrafo 2 — Fases 1 y 2: Emirato dependiente (711–756), parte del Imperio Árabe cuyo gobernador dependía del Califa de Damasco (emir = caudillo árabe; califa = príncipe sarraceno con poder religioso y civil). Emirato independiente (756–912): Abderramán, príncipe omeya, se proclama emir independiente frente a los abasidas, con capital en Córdoba. La cultura oriental atrae a los hispanovisigodos, pero surgen dos problemas: la presión cristiana y la confrontación entre árabes e hispanomusulmanes.
• Párrafo 3 — Fase 3: Califato de Córdoba (ss. X–XI): Abderramán III proclama un califato independiente de Bagdad y forja un concepto nacionalista hispanomusulmán. El territorio se expande notablemente con Almanzor (s. X) y Córdoba se convierte en la ciudad más rica e importante de Europa.
• Párrafo 4 — Fases 4 y 5: Reinos de Taifas (ss. XI–XII, hasta 1147): tras la muerte de Almanzor el Califato se desmembra en taifas (grupos políticos de número variable: Córdoba, Valencia, Sevilla, Zaragoza...), época de gran esplendor cultural pese a la fragmentación. Invasiones africanas (ss. XI–XII): algunas taifas se alían con tribus islámicas africanas —almorávides (bereberes), almohades y benimerines (aliados de Granada)— hasta su derrota cristiana en la Batalla del Salado (1340), con la toma de Gibraltar y su abandono de la Península.
• Párrafo 5 — Fase 6: Reino de Granada (1231–1492, ss. XIII–XIV): Bajo la dinastía nazarí (con gran riqueza y cultura durante el periodo de Boabdil/Boaddil), resiste como último bastión hasta que en 1492 los Reyes Católicos conquistan Granada.
• Conclusión: A lo largo de casi ocho siglos —especialmente en Andalucía, la zona controlada durante más tiempo—, el dominio musulmán dejó una profunda huella cultural y de personalidad que pervive en la España actual.""",
        ["tema3", "ensayo", "parte2", "arabes", "plan-maestro"],
    ),
    (
        "f1526d7e",  # #020
        "ENSAYO MAESTRO 4 (50%): Desarrolla la civilización árabe y la cultura hispanoárabe (orígenes, carácter socioeconómico, lengua, ciencia, filosofía, literatura y su legado en Europa).",
        """• Introducción breve: Desde el siglo X, Al-Ándalus y Córdoba se convirtieron en el centro cultural y científico de Occidente, superando ampliamente a la Europa cristiana y ejerciendo una influencia decisiva como puente entre Oriente y Europa.
• Párrafo 1 — Dos momentos de la civilización árabe y carácter urbano/comercial: Se formó en dos etapas: la dinastía Omeya (Damasco 661–750; Córdoba 756–1031), con influencia griega/helenística, y la dinastía Abasida (Bagdad 750–1258), con influencia persa oriental. Tuvo un marcado carácter urbano y económico (grandes ciudades: Bagdad, Damasco, Cairo, Alejandría), ideales de riqueza, lujo y bienestar, una burguesía numerosa y un intenso comercio mundial (papel, pólvora, seda, cristal).
• Párrafo 2 — Sociedad y florecimiento comercial en Al-Ándalus: La sociedad hispanoárabe (árabes + numerosos hispanovisigodos convertidos o muladíes) siguió los modelos de Damasco y Bagdad. Su florecimiento comercial hasta Oriente y los países cristianos (seda, cuero, cerámica, plata, vidrio) propagó adelantos científicos y técnicos; los reinos cristianos acudían a Córdoba en busca de arquitectos, médicos y cantantes.
• Párrafo 3 — Lengua árabe, ciencias y filosofía: El árabe como lengua oficial cultural permitía tanto una expresión poética refinada como formulaciones abstractas, filosóficas y científicas. Al traducir y comentar textos griegos e indios, pusieron las bases de las ciencias modernas en Europa (ciencias exactas y experimentales desde el s. XII: aritmética, geometría, astronomía, medicina, química, física, farmacología; sistema decimal, destilación). En filosofía destaca Averroes (s. XII, desterrado por el fanatismo de almorávides y almohades), comentador de Aristóteles que revolucionó el pensamiento político y teológico europeo afirmando que la religión es necesaria para construir la civilización.
• Párrafo 4 — Literatura hispanoárabe (poesía y prosa): La poesía evolucionó desde la tradición árabe del desierto, el nomadismo y la guerra (dunas, palmeras, caballos, camellos) hacia la sobriedad occidental, alcanzando gran esplendor desde el s. XI (virtuosismo formal, estrofas, rimas; poeta Ibn Zaydún) e incluyendo poemas bilingües: las moaxajas, cuya parte final en romance —la jarcha, con grafía árabe— es el primer testimonio escrito en lengua romance. En prosa destacan El collar de la paloma de Ibn Hazm (ss. X–XI, epístola sobre el amor) y los cuentos y fábulas, origen de la novela europea.
• Conclusión: Gracias a su dinamismo urbano, científico y literario —reforzado por la labor traductora judía—, Al-Ándalus actuó como punto de contacto indispensable entre Oriente y Europa.""",
        ["tema3", "ensayo", "parte2", "arabes", "civilizacion", "plan-maestro"],
    ),
    (
        "32682ffe",  # #013 (REVIEWED - FSRS intact)
        "ENSAYO MAESTRO 5 (50%): Explica la religión del Islam y la convivencia de las minorías religiosas en Al-Ándalus (muladíes, mozárabes y judíos).",
        """• Introducción breve: La Hispania musulmana se caracterizó por la convivencia de musulmanes, cristianos y judíos bajo un sistema de respeto a la pluralidad religiosa que contrastó tanto con la persecución visigoda cristiana como con los episodios posteriores de intolerancia.
• Párrafo 1 — La religión del Islam y la tolerancia tributaria: El Islam, religión oficial del Imperio, es un monoteísmo basado en un conjunto de prácticas religiosas que no aboga por el abandono de las riquezas ni de los placeres. Mantuvo respeto por la pluralidad religiosa siempre que se respetara el Islam y a cambio de tributos, con la notable excepción de las tribus africanas (almorávides y benimerines; también el fanatismo de almorávides y almohades que desterró a Averroes).
• Párrafo 2 — Conversión mayoritaria y los muladíes: La mayoría de los pobladores hispanovisigodos e hispanorromanos se convirtieron al Islam y adoptaron la lengua, costumbres y religión árabes (muladíes). Las causas principales fueron las ventajas económicas y sociopolíticas y el atractivo de una cultura superior.
• Párrafo 3 — Los mozárabes (cristianos en territorio árabe): Arabizados pero fieles al cristianismo y de lengua latina, aumentaban a medida que avanzaba la Reconquista. Carecían de privilegios políticos, pero gozaron de notable libertad religiosa (templos, escuelas) y vivían en barrios propios con leyes y costumbres hispanorromanas y visigodas, gobernados por un conde cristiano. Sin embargo, su actitud hostil hacia el Islam (considerando a Mahoma el Anticristo) provocó persecuciones, y su cultura decayó rápidamente en territorio musulmán (se conservan textos del s. IX).
• Párrafo 4 — Los judíos (de la persecución visigoda al siglo de oro sefardita): Llegados con los romanos, fueron una minoría rica y comercialmente activa en el periodo visigodo, pero sufrieron dura persecución bajo los visigodos cristianos, por lo que apoyaron la invasión árabe. En Al-Ándalus se integraron plenamente en la sociedad, el comercio y la política (embajadores, consejeros, ministros), viviendo en juderías con libertad religiosa y leyes propias. El siglo X fue el siglo de oro de la cultura judía sefardita, y su labor traductora de textos árabes resultó esencial para la ciencia y filosofía europeas.
• Conclusión: Aunque no estuvo exenta de tensiones ni de retrocesos bajo las invasiones africanas, la pluralidad religiosa de Al-Ándalus generó una fecunda convivencia cultural cuya huella transformó el pensamiento medieval europeo.""",
        ["tema3", "ensayo", "parte2", "religion", "minorias", "plan-maestro"],
    ),
    (
        "e8f42643",  # #019
        "ENSAYO MAESTRO 6 (50%): Analiza la especificidad de la Edad Media en Hispania frente a Europa, la invasión de los bárbaros y el papel de la Iglesia.",
        """• Introducción breve: La Edad Media abarca del siglo V (invasión bárbara del Imperio romano; 409 en Hispania) al siglo XV (toma de Constantinopla por los turcos; en 1492 los Reyes Católicos conquistan Granada). Aunque comparte raíces con Europa, la Península Ibérica vivió una trayectoria única.
• Párrafo 1 — Edad Media europea frente a la española: En Europa, la nueva sociedad se fundó sobre la religión cristiana y la cultura romana, con la Iglesia y el poder político compitiendo pacíficamente en la formación de las naciones. En España hubo tres periodos: Hispania visigoda (similar a Europa), Hispania musulmana (base en la civilización musulmana, el Islam y la cultura oriental en árabe) y la Reconquista (simultánea a la etapa musulmana), que no continúa la tradición visigótica sino que crea algo nuevo, con un peso de la Iglesia aún mayor que en Europa en la organización y la educación.
• Párrafo 2 — Quiénes eran los bárbaros y la política de Roma: Tribus nómadas en las fronteras del Imperio que suponían una amenaza continua: eslavos, búlgaros, magiares y germanos (los más temidos: francos, godos, sajones, alemanes, vándalos...). Roma combinó dos políticas: lucha abierta y alianzas militares (defendían territorios asignados dentro del Imperio).
• Párrafo 3 — Crisis del siglo IV, Bizancio y papel de la Iglesia: En el s. IV los bárbaros aprovechan la debilidad imperial (saqueos, invasiones, ocupaciones) y en 330 d.C. la capital se traslada a Constantinopla (antes Bizancio). Las provincias orientales permanecen independientes hasta el s. XV (imperio turco), mientras las occidentales caen formando un conglomerado de pueblos bárbaros. En ese caos, la Iglesia actúa como árbitro entre los bárbaros y la antigua sociedad romana para intentar mantener el orden.
• Párrafo 4 — La invasión de Hispania (409) y los cuatro pueblos: Llegan suevos (Galicia; aliados de Roma, luego independientes hasta ser anexionados por los visigodos en el s. VI), vándalos (zona meridional; destructores, pasan a África), alanos (centro y sureste; pasan a África) y visigodos (Meseta central; llegan en 416), quienes consolidarán la continuación de la cultura romana.
• Conclusión: Así, las invasiones bárbaras transformaron el Occidente romano bajo la mediación estabilizadora de la Iglesia, mientras que en Hispania la posterior llegada musulmana y la Reconquista imprimieron a la Edad Media un carácter irrepetible.""",
        ["tema3", "ensayo", "parte2", "introduccion", "barbaros", "plan-maestro"],
    ),
]

DECK3_REWRITE_BLOCKS = [
    (
        "fcaea1bf",  # #024
        "BLOQUE ENSAYO · Visigodos 1: Origen de los visigodos, relación con Roma y con los otros pueblos bárbaros de la Península.",
        """• Origen y llegada: Los godos son germanos (divididos en ostrogodos y visigodos) y actuaban como federados de Roma en la defensa de sus fronteras. En el s. IV emigran hacia el Oeste empujados por los hunos y se convierten al cristianismo arriano (oriental). En el s. V se asientan como nación en la Galia y la Provincia Tarraconense como aliados de Roma bajo Ataúlfo.
• Invasión de Hispania (409) y otros pueblos bárbaros:
  - Suevos (Galicia): primero aliados de Roma, luego independientes hasta el s. VI, cuando son vencidos y anexionados por los visigodos (Leovigildo).
  - Vándalos (zona meridional): destructores; acaban desplazándose hacia África.
  - Alanos (centro y sureste): también acaban marchándose a África.
  - Visigodos (Meseta central): llegan en el s. V (416; Hispania visigoda: 414–s. VIII) y acaban imponiendo su hegemonía peninsular.
• Vocabulario clave (nivel 300): federados, cristianismo arriano, asentarse, anexionar, hegemonía.""",
        ["tema3", "ensayo", "parte2", "visigodos", "bloque-parrafo", "examen-2014"],
    ),
    (
        "9d48610a",  # #022
        "BLOQUE ENSAYO · Visigodos 2: Principales líderes visigodos (Ataúlfo, Leovigildo, Recaredo, Don Rodrigo) y las tres fases de su presencia.",
        """• Tres fases (s. V [414] – s. VIII):
  1. Dependencia de Roma (s. V): provincia/aliados de Roma.
  2. Hegemonía visigoda (ss. V–VI): sociedad doble sin asimilación; capitales Tolosa (Francia) y Toledo (s. VI).
  3. Asimilación / integración hispanovisigoda (ss. VI–VII): unificación religiosa (catolicismo) y legal (Liber Judiciorum, s. VII).
• Principales líderes:
  - Ataúlfo (s. V): guía el asentamiento visigodo en la Galia y la Tarraconense como aliados de Roma.
  - Leovigildo: vence a los suevos y busca unificar visigodos e hispanorromanos imponiendo el arrianismo, pero sin éxito.
  - Recaredo: se convierte al catolicismo (victoria de la religión mayoritaria hispanorromana); consecuencias: impulso del elemento hispanorromano (más culto) y colaboración política con la Iglesia (Concilios).
  - Don Rodrigo (s. VIII): derrotado por los árabes (Tarik) tras las luchas civiles sucesorias frente a los hijos de Witiza.
• Vocabulario clave (nivel 300): asimilación, unificación, conversión, luchas civiles.""",
        ["tema3", "ensayo", "parte2", "visigodos", "bloque-parrafo", "examen-2014"],
    ),
    (
        "f0251084",  # #023
        "BLOQUE ENSAYO · Visigodos 3: Sistema político, social y administrativo de la civilización visigoda.",
        """• Continuidad socioeconómica: Solo cambiaron las estructuras políticas; se mantuvo la estructura social y económica hispanorromana (con matices), porque al llegar ya llevaban muchos años en contacto con Roma y habían adoptado muchas costumbres romanas.
• Sistema político y administrativo:
  - Monarquía electiva (no hereditaria): votaban los visigodos y, más tarde, también los obispos hispanorromanos.
  - Carácter absoluto, pero asistido por el aula regia (nobles + obispos hispanovisigodos). Por la cristianización, la monarquía estuvo cada vez más influida por los obispos.
  - Concilios (ej. Concilio de Toledo): asambleas convocadas por el rey, los nobles y los obispos para resolver asuntos nacionales y religiosos.
  - Capitales: primero Tolosa (Francia) y desde el s. VI Toledo.
• Evolución social y jurídica: En fases 1 y 2 existió una sociedad doble con sistemas jurídicos distintos (los visigodos controlaban gobierno, propiedades territoriales y funcionarios civiles y eclesiásticos). En el s. VII, el Liber Judiciorum (Libro de las leyes) estableció la unificación legal (mismas leyes para visigodos e hispanorromanos), clave para la unidad nacional.""",
        ["tema3", "ensayo", "parte2", "visigodos", "bloque-parrafo", "examen-2014"],
    ),
    (
        "2905faa8",  # #021
        "BLOQUE ENSAYO · Visigodos 4: Relaciones de los visigodos con la Iglesia católica, el arrianismo y los judíos.",
        """• Evolución religiosa (arrianismo → catolicismo): Al emigrar en el s. IV se habían convertido al cristianismo arriano (oriental). Leovigildo intentó imponerlo para unificar el reino, sin éxito. Con la conversión de Recaredo triunfó el catolicismo, religión mayoritaria de los hispanorromanos.
• Papel de la Iglesia:
  - Representó a los hispanorromanos y la herencia romana, manteniendo una estructura jerárquica heredada de Roma.
  - Facilitó la asimilación visigoda de la lengua, la religión y la cultura hispanorromanas (figura destacada: el obispo San Isidoro de Sevilla).
  - Colaboró directamente en la política nacional a través de los Concilios y el aula regia, ganando creciente peso sobre la monarquía.
• Relación con los judíos: Llegados con los romanos, durante el periodo visigodo inicial fueron una minoría rica y comercialmente activa; sin embargo, bajo el periodo visigodo cristiano sufrieron una dura persecución, motivo por el cual apoyaron la invasión árabe de 711.""",
        ["tema3", "ensayo", "parte2", "visigodos", "bloque-parrafo", "examen-2014"],
    ),
]

DECK3_NEW_BLOCKS = [
    (
        "BLOQUE ENSAYO · Al-Ándalus 1: Causas de la invasión de 711, rapidez de la conquista y los dos Emiratos (711–912).",
        """• Invasión de 711: Llegan árabes y bereberes en medio de una guerra civil visigoda entre los hijos del rey Witiza y don Rodrigo. No fue una conquista planeada, sino fruto de la alianza de los árabes con los hijos de Witiza. La Península se conquistó en un periodo muy corto (pocos meses), aunque los árabes no pudieron pasar de Francia.
• Emirato dependiente (711–756): Al-Ándalus era parte del Imperio Árabe y su gobernador dependía del Califa de Damasco (emirato = territorio gobernado por un caudillo árabe; califa = príncipe sarraceno con poder religioso y civil, como Mahoma).
• Emirato independiente (756–912): Abderramán, príncipe omeya, es reconocido emir independiente frente al Imperio Abasida, fijando la capital en Córdoba. La cultura oriental ejercía un gran atractivo sobre los hispanovisigodos por su superioridad cultural. No obstante, surgieron dos problemas: (1) comienza la presión de los reinos cristianos y (2) la confrontación entre árabes e hispanomusulmanes.""",
        ["tema3", "ensayo", "parte2", "arabes", "bloque-parrafo"],
    ),
    (
        "BLOQUE ENSAYO · Al-Ándalus 2: Apogeo y desmembramiento — Califato de Córdoba (ss. X–XI) y Reinos de Taifas (ss. XI–XII).",
        """• Califato de Córdoba (ss. X–XI):
  - Abderramán III proclama un califato independiente de la autoridad de Bagdad (poder civil y religioso propio).
  - Se crea un concepto nacionalista hispanomusulmán.
  - Se expande el territorio, especialmente con Almanzor (s. X).
  - Córdoba se convierte en la ciudad más rica e importante de Europa y Al-Ándalus pasa a ser el punto de referencia cultural y científico de todo Occidente.
• Reinos de Taifas (ss. XI–XII, hasta 1147):
  - Tras la muerte de Almanzor, el Califato se desmembra en «taifas» (grupos políticos cuyo número varía).
  - Ejemplos principales: Córdoba, Valencia, Sevilla, Zaragoza...
  - Paradoja histórica: a pesar de la fragmentación y debilidad política, fue una época de gran esplendor cultural.""",
        ["tema3", "ensayo", "parte2", "arabes", "bloque-parrafo"],
    ),
    (
        "BLOQUE ENSAYO · Al-Ándalus 3: Declive y final — Invasiones africanas (ss. XI–XII) y Reino de Granada (1231–1492).",
        """• Invasiones africanas (ss. XI–XII):
  - Ante el avance cristiano, algunos reinos taifas se alían con tribus islámicas africanas: almorávides (bereberes), almohades y, más tarde, benimerines (aliados del Reino de Granada).
  - Su rigorismo religioso rompió la tolerancia anterior (excepción a la pluralidad religiosa con almorávides y benimerines; destierro de Averroes por el fanatismo de almorávides y almohades).
  - Derrota definitiva: los cristianos vencen a las tribus africanas en la Batalla del Salado (1340), lo que conlleva la toma de Gibraltar y el abandono de la Península por estas tribus.
• Reino de Granada (1231–1492, ss. XIII–XIV):
  - Gobernado por la dinastía nazarí.
  - Durante el periodo de Boabdil (Boaddil) mantuvo gran riqueza y esplendor cultural.
  - En 1492, los Reyes Católicos conquistan Granada, último reino árabe en la Península, cerrando la Edad Media hispánica.""",
        ["tema3", "ensayo", "parte2", "arabes", "bloque-parrafo"],
    ),
    (
        "BLOQUE ENSAYO · Civilización Árabe 1: Dos momentos (Omeya/Abasida), carácter urbano-económico y esplendor comercial de Al-Ándalus.",
        """• Dos momentos de formación:
  1. Dinastía Omeya (Damasco 661–750; Emirato y Califato de Córdoba 756–1031): influencia de la cultura griega (helenística).
  2. Dinastía Abasida (Bagdad 750–1258): influencia del imperio y la civilización persa oriental.
• Carácter urbano y económico: Frente al mundo rural europeo, la civilización árabe se articula en grandes ciudades (Bagdad, Damasco, Cairo, Alejandría), ideales de riqueza, lujo y bienestar, una burguesía numerosa y una intensa artesanía y comercio mundial (papel, pólvora, seda, cristal...).
• Sociedad y economía hispanoárabe: Integrada por árabes y numerosos hispanovisigodos convertidos (muladíes), siguió las formas de Damasco y Bagdad. Al-Ándalus vivió un florecimiento comercial hasta Oriente y los países cristianos (seda, cuero, cerámica, plata, vidrio) que propagó adelantos científicos y técnicos. Desde el s. X, Córdoba y las ciudades andalusíes superaban a la Europa cristiana, que enviaba a buscar allí arquitectos, médicos y cantantes.""",
        ["tema3", "ensayo", "parte2", "civilizacion", "bloque-parrafo"],
    ),
    (
        "BLOQUE ENSAYO · Civilización Árabe 2: Lengua árabe, ciencias exactas/experimentales y filosofía (Averroes) como base de la ciencia europea.",
        """• El árabe como lengua oficial cultural: Permitía una expresión poética refinada (versificación) y formulaciones abstractas, filosóficas y científicas.
• Traducción y bases de las ciencias modernas: Los árabes tradujeron textos griegos e indios de filosofía y matemáticas añadiendo comentarios propios. Así sentaron las BASES DE LAS CIENCIAS MODERNAS EN EUROPA, con la Península Ibérica como punto de contacto esencial entre Oriente y Europa.
• Ciencias exactas y experimentales (base del desarrollo científico europeo desde el s. XII): Aritmética, geometría, astronomía, medicina, química, física y farmacología; aportaciones como el sistema decimal y la destilación.
• Filosofía hispanoárabe — Averroes (s. XII): Filósofo hispanomusulmán comentador de Aristóteles; revolucionó el pensamiento político y teológico de Europa, sosteniendo no obstante que la religión es necesaria para la construcción de la civilización. Fue desterrado por el fanatismo religioso de almorávides y almohades.""",
        ["tema3", "ensayo", "parte2", "civilizacion", "ciencia", "bloque-parrafo"],
    ),
    (
        "BLOQUE ENSAYO · Civilización Árabe 3: Literatura hispanoárabe — evolución de la poesía (moaxajas y jarchas) y la prosa (Ibn Hazm y cuentos).",
        """• Evolución de la poesía hispanoárabe:
  1. Al principio es una continuación de la poesía árabe tradicional: temas del desierto, nomadismo y guerra, con imágenes de dunas, palmeras, caballos y camellos.
  2. Más tarde se aúna la sobriedad occidental.
  3. A partir del s. XI alcanza gran importancia (ej. Ibn Zaydún), destacando por el virtuosismo formal, la división en estrofas y las rimas.
• Moaxajas y jarchas: Poemas bilingües llamados moaxajas; su parte en romance se llama «jarcha» y constituye el primer testimonio escrito en lengua romance que existe (aunque redactado con grafía árabe).
• Prosa literaria hispanoárabe:
  - El collar de la paloma de Ibn Hazm (ss. X–XI): epístola literaria sobre el amor.
  - Cuentos y fábulas: serán el origen de la novela europea.""",
        ["tema3", "ensayo", "parte2", "civilizacion", "literatura", "bloque-parrafo"],
    ),
    (
        "BLOQUE ENSAYO · Religión y Minorías 1: El Islam, los muladíes y la situación y decadencia cultural de los mozárabes.",
        """• La religión del Islam: Religión oficial del Imperio, caracterizada por el monoteísmo, un conjunto de prácticas religiosas y el hecho de no abogar por el abandono ni de las riquezas ni de los placeres. Respetó la pluralidad religiosa siempre que se respetara el Islam y a cambio de tributos (excepción: época de almorávides y benimerines).
• Muladíes: La mayoría de los hispanovisigodos e hispanorromanos se convirtieron al Islam (aceptando lengua, costumbres y religión árabes) por las ventajas económicas y sociopolíticas y el atractivo de una cultura superior.
• Mozárabes: Cristianos que vivían en territorio árabe (arabizados), cuyo número aumentaba a medida que avanzaba la Reconquista. Sin privilegios políticos, gozaron de notable libertad religiosa (templos, escuelas) y vivían en barrios propios con leyes y costumbres hispanorromanas y visigodas, gobernados por un «conde» cristiano; conservaban la lengua latina. Sin embargo, su actitud hostil hacia el Islam (Mahoma como Anticristo) desencadenó persecuciones, y su cultura decayó rápidamente en territorio musulmán (se conservan textos del s. IX).""",
        ["tema3", "ensayo", "parte2", "religion", "minorias", "bloque-parrafo"],
    ),
    (
        "BLOQUE ENSAYO · Religión y Minorías 2: Trayectoria histórica de los judíos en Hispania (de Roma al siglo de oro sefardita y la traducción).",
        """• Llegada y periodo visigodo: Llegan a Hispania con los romanos. En el periodo visigodo inicial constituyen una minoría rica y comercialmente activa de gran importancia. Sin embargo, durante el periodo visigodo cristiano sufren una dura persecución, por lo que apoyan la invasión árabe de 711.
• Integración en Al-Ándalus: En el periodo árabe se integran rápidamente en la sociedad, el comercio y la política (desempeñando cargos como embajadores, consejeros y ministros). Viven en las juderías (barrios propios), donde ejercen libremente su religión y se gobiernan por sus leyes y preceptos tradicionales.
• Esplendor y legado cultural: El siglo X representa el siglo de oro de la cultura judía sefardita en España. Su actividad cultural más trascendental fue la labor traductora medieval de textos árabes, que supuso aportaciones esenciales para la ciencia y la filosofía europeas.""",
        ["tema3", "ensayo", "parte2", "religion", "minorias", "bloque-parrafo"],
    ),
]

DECK3_NEW_NIVEL300 = [
    (
        "EXPRESIÓN NIVEL 300 · Estructura del ensayo: ¿Cómo organizar la introducción, los párrafos de desarrollo y la conclusión para cumplir la rúbrica de Marisol?",
        """• Regla de oro de la profesora: Nuevo párrafo para cada idea nueva, orden lógico claro, breve introducción y conclusión final (sin diccionario).
• 1. Introducción breve (3–4 líneas): Sitúa cronológicamente el tema y plantea el hilo conductor.
  - Fórmulas modelo: «Entre los siglos V y XV, la Península Ibérica experimentó...»; «Para comprender [tema], es imprescindible analizar...»; «A lo largo de este ensayo se examinarán...».
• 2. Desarrollo (1 idea principal = 1 párrafo con datos concretos del PPT):
  - Apertura de párrafo: «En primer lugar, conviene señalar que...»; «En cuanto al sistema político...»; «Por otra parte, en el ámbito religioso...»; «Posteriormente, durante la tercera fase...».
  - Evita resumir en abstracto: incluye siempre fechas, nombres, instituciones y causas/consecuencias concretas.
• 3. Conclusión última (3–4 líneas): Sintetiza el legado histórico sin repetir literalmente lo anterior.
  - Fórmulas modelo: «En conclusión / En definitiva, ...»; «En suma, aunque [limitación], [logro principal] sentó las bases de...».""",
        ["tema3", "ensayo", "parte2", "nivel-300", "estructura"],
    ),
    (
        "EXPRESIÓN NIVEL 300 · Conectores académicos de causa, consecuencia, contraste y énfasis aplicados a Tema 3.",
        """• Causa: «a raíz de» (a raíz de la guerra civil visigoda), «debido a» (debido a su superioridad cultural), «puesto que / ya que» (puesto que ya estaban muy romanizados).
• Consecuencia: «por consiguiente / por tanto / en consecuencia» (por consiguiente, Córdoba se convirtió en...), «lo cual conllevó / dio lugar a» (lo cual dio lugar a la unificación legal), «de ahí que + subj.» (de ahí que los judíos apoyaran la invasión).
• Contraste y matización: «no obstante / sin embargo» (no obstante, las luchas civiles debilitaron el reino), «mientras que / en contraste con / a diferencia de» (a diferencia de Europa, Hispania vivió una etapa musulmana), «si bien / aunque» (si bien gozaron de libertad religiosa, carecían de privilegios políticos).
• Énfasis y adición: «cabe destacar que», «asimismo / además», «resulta fundamental señalar que», «en particular».""",
        ["tema3", "ensayo", "parte2", "nivel-300", "conectores"],
    ),
    (
        "VOCABULARIO NIVEL 300 (sin diccionario) · Bárbaros y Visigodos: define y usa en contexto 10 términos clave del PPT.",
        """• Tribus nómadas / federados: pueblos que vivían en las fronteras de Roma y luego defendían territorios asignados como aliados militares.
• Árbitro: papel mediador de la Iglesia entre los bárbaros y la antigua sociedad romana para mantener el orden.
• Hegemonía: supremacía política y territorial visigoda (fase 2, ss. V–VI).
• Sociedad doble / sistemas jurídicos distintos: separación legal y social inicial entre visigodos e hispanorromanos.
• Asimilación / integración: proceso (ss. VI–VII) por el que los visigodos adoptan lengua, religión católica y cultura hispanorromanas.
• Cristianismo arriano (arrianismo): rama oriental del cristianismo adoptada por los visigodos en el s. IV e impuesta sin éxito por Leovigildo.
• Unificación legal (Liber Judiciorum): aplicación de las mismas leyes para todos los habitantes del reino (s. VII).
• Monarquía electiva / aula regia / concilios: rey votado (no hereditario), asistido por nobles y obispos; asambleas para asuntos nacionales y religiosos.
• Estructura jerárquica: organización de la Iglesia heredada de Roma.""",
        ["tema3", "ensayo", "parte2", "nivel-300", "vocabulario", "visigodos"],
    ),
    (
        "VOCABULARIO NIVEL 300 (sin diccionario) · Invasión y Fases de Al-Ándalus: define y usa en contexto los términos clave del PPT.",
        """• Predominio (árabe ss. VIII–X; cristiano ss. X–XIV): superioridad territorial y política cambiante en la Península.
• Facción visigoda: bando en la guerra civil (los hijos de Witiza aliados con los árabes frente a don Rodrigo).
• Emir / Emirato: caudillo árabe / territorio gobernado por él (dependiente de Damasco 711–756; independiente con Abderramán I 756–912).
• Califa / Califato: príncipe sarraceno con poder religioso y civil (como Mahoma); Abderramán III crea el Califato de Córdoba independiente de Bagdad.
• Concepto nacionalista hispanomusulmán: identidad política propia forjada durante el Califato de Córdoba.
• Desmembrarse / taifas: fragmentación del Califato tras la muerte de Almanzor en grupos políticos independientes de número variable.
• Tribus islámicas africanas: almorávides (bereberes), almohades y benimerines (derrotadas en la Batalla del Salado, 1340).
• Dinastía nazarí: familia gobernante del último reino musulmán, Granada (1231–1492; Boabdil).""",
        ["tema3", "ensayo", "parte2", "nivel-300", "vocabulario", "arabes"],
    ),
    (
        "VOCABULARIO NIVEL 300 (sin diccionario) · Civilización, Ciencia y Literatura Hispanoárabe: términos clave del PPT.",
        """• Carácter urbano y económico / burguesía numerosa: rasgo definitorio de la civilización árabe frente a la Europa rural.
• Florecimiento comercial / propagación: auge mercantil que difundió adelantos científicos y técnicos desde Oriente.
• Punto de contacto / punto de referencia: papel de la Península Ibérica y de Al-Ándalus entre Oriente y Occidente desde el s. X.
• Formulaciones abstractas: capacidad científica y filosófica del árabe como lengua oficial cultural.
• Comentador / desterrado / fanatismo religioso: Averroes comentó a Aristóteles y fue desterrado por el fanatismo de almorávides y almohades.
• Sobriedad occidental / virtuosismo formal: evolución de la poesía hispanoárabe desde el s. XI (estrofas y rimas).
• Moaxaja / jarcha / grafía árabe: poema bilingüe y su estrofa final en romance, primer testimonio escrito en lengua romance con alfabeto árabe.
• Epístola literaria: género de El collar de la paloma de Ibn Hazm (ss. X–XI).""",
        ["tema3", "ensayo", "parte2", "nivel-300", "vocabulario", "civilizacion"],
    ),
    (
        "VOCABULARIO NIVEL 300 (sin diccionario) · Islam y Minorías Religiosas: términos clave del PPT.",
        """• Monoteísmo: creencia en un solo Dios; pilar del Islam junto con un conjunto de prácticas religiosas.
• Pluralidad religiosa / tributos: convivencia respetuosa con cristianos y judíos a cambio de impuestos y respeto al Islam.
• Convivencia: coexistencia de cristianos, musulmanes y judíos en la Hispania medieval.
• Muladíes: hispanovisigodos convertidos al Islam que adoptaron lengua, costumbres y religión árabes por ventajas económicas/sociopolíticas y atractivo cultural.
• Mozárabes: cristianos arabizados que permanecieron en territorio musulmán con libertad religiosa, lengua latina y barrios propios bajo un conde cristiano, pero sin privilegios políticos.
• Decadencia cultural / actitud hostil / persecuciones: retroceso de la cultura mozárabe y represión derivada de considerar a Mahoma el Anticristo.
• Juderías / cultura sefardita / preceptos tradicionales: barrios judíos con autogobierno religioso y legal; siglo X = siglo de oro sefardita.
• Labor traductora: aportación decisiva de los judíos españoles al transmitir textos árabes a la ciencia y filosofía europeas.""",
        ["tema3", "ensayo", "parte2", "nivel-300", "vocabulario", "religion"],
    ),
]

# ==============================================================================
# DECK 4: 4 · Comparación: arte visigodo y musulmán (20%) -> 15 PURE COMPARATIVE CARDS
# ==============================================================================

DECK4_REWRITE_IMAGES = [
    (
        "90db40c2",  # #027 -> Image A
        "COMPARAR (Imagen A): A = Interior de San Pedro de la Nave (Zamora, 691); B = Interior de la Mezquita de Córdoba (785–s. X). Haz una comparación integrada.",
        """• Identificación y eje común: Ambas obras son arquitectura religiosa que emplea el arco de herradura y columnas con capiteles como soporte; además, la Mezquita de Córdoba se comenzó hacia 785 (Abderramán I) sobre una antigua iglesia visigoda, heredando el arco de herradura.
• Espacio y escala: Mientras que el interior visigodo (A) presenta un espacio pequeño, cerrado, austero y pesado en piedra con un arco sencillo, el interior musulmán (B) despliega un amplio «bosque de columnas» y juegos espaciales arquitectónicos que diluyen los límites del recinto.
• Arcos y color: A diferencia de la sobriedad monocroma y estructural de A, B superpone arcos de herradura y de medio punto policromos (y, en ampliaciones posteriores como la de Al-Hakam II, arcos entrecruzados y lobulados ornamentales).
• Conclusión sintética: El arte musulmán adopta el arco de herradura visigodo, pero lo transforma mediante la policromía, la multiplicación espacial y el recargamiento decorativo.""",
        "/media/span321_t3_cmp_A.png",
        ["tema3", "comparacion", "parte3", "imagen", "arquitectura"],
    ),
    (
        "0f9445b1",  # #025 -> Image B
        "COMPARAR (Imagen B): A = Capitel de San Pedro de la Nave (Zamora, s. VII); B = Capitel de «avispero» de Medina az-Zahra (Córdoba, 936–966). Haz una comparación integrada.",
        """• Semejanza estructural y decorativa: Ambos son capiteles ricamente labrados cuya ornamentación cubre por completo la superficie y que se integran en la arquitectura (en el arte visigodo no existe escultura independiente).
• Iconografía y figuras humanas: Mientras que el capitel visigodo (A) representa una escena religiosa narrativa con figuras humanas esquemáticas (el sacrificio de Abraham —junto a Daniel en la cueva de los leones en otros capiteles— enmarcadas por animales y flores simbólicas), el capitel musulmán (B) carece por completo de figuras humanas, prohibidas por el Islam.
• Técnica y estilo: Frente al bajorrelieve visigodo más plano y en piedra maciza (San Pedro tuvo un artista tosco geométrico y otro más delicado en escenas, hojas y zarcillos), B deriva del capitel corintio griego ejecutado mediante trepanado profundo (ranuras circulares menudas), logrando un efecto calado de «avispero» de gran delicadeza.
• Conclusión sintética: A narra un mensaje bíblico mediante figuración simbólica, mientras que B busca la delicadeza ornamental pura y anicónica.""",
        "/media/span321_t3_cmp_B.png",
        ["tema3", "comparacion", "parte3", "imagen", "escultura"],
    ),
    (
        "7985ed23",  # #030 -> Image C
        "COMPARAR (Imagen C): A = Pilastra labrada de Mérida (Alcazaba); B = Yesería de Medina az-Zahra (Córdoba, s. X). Haz una comparación integrada.",
        """• Semejanza: Ambas piezas muestran ornamentación arquitectónica en bajorrelieve adosada a elementos constructivos (pilastra = pilar/columna cuadrangular adosada a un muro; yesería = revestimiento de paredes reales).
• Materiales y ejecución: A diferencia de la piedra visigoda (A), donde los motivos aparecen toscamente labrados en bajorrelieve, el arte hispanoárabe (B) utiliza materiales blandos como el yeso porque facilitan inscribir adornos con gran perfección y delicadeza.
• Motivos ornamentales: Mientras que A repite motivos geométricos (círculos, rosetas, cruces) de aspecto rígido y esquemático, B desarrolla un ataurique (motivos florales muy estilizados) fluido, tupido y refinado, comparable a obras del Oriente Medio.
• Conclusión sintética: El contraste entre la piedra geométrica y tosca de A y el yeso vegetal estilizado de B resume el paso de la austeridad visigoda a la delicadeza y horror vacui musulmán.""",
        "/media/span321_t3_cmp_C.png",
        ["tema3", "comparacion", "parte3", "imagen", "decoracion"],
    ),
    (
        "a9ae0796",  # #031 -> Image D
        "COMPARAR (Imagen D): A = Corona votiva de Recesvinto (Tesoro de Guarrazar, s. VII); B = Bote de marfil de Zamora (s. X). Haz una comparación integrada.",
        """• Semejanza: Ambas son obras cumbre de las artes suntuarias/decorativas, elaboradas con materiales de lujo y una minuciosidad que demuestra gran maestría técnica.
• Materiales y función: Mientras que A (obra de arte más importante del periodo visigodo, hallada en Guarrazar en 1859) está hecha en oro con esmeraldas, zafiros y perlas y cumplía una función religiosa —corona votiva suspendida sobre el altar tras coronar al rey (649–672), con letras colgantes de su nombre—, B es un objeto civil cortesano de marfil tallado.
• Estética y motivos: Frente al aspecto rico pero algo más pesado y simbólico-cristiano de la orfebrería visigoda (A), B refleja el refinado gusto oriental y persa con pavos reales y gacelas (símbolo lírico de la mujer amada en la poesía árabe) dispuestos con el característico desdoblamiento simétrico sobre un eje central.
• Conclusión sintética: El lujo visigodo se concentra en la orfebrería áurea votiva para la Iglesia, en tanto que el hispanoárabe destaca por el refinamiento cortesano de las artes decorativas de inspiración oriental.""",
        "/media/span321_t3_cmp_D.png",
        ["tema3", "comparacion", "parte3", "imagen", "artes-decorativas"],
    ),
    (
        "bb4b2a7e",  # #033 -> Image E
        "COMPARAR (Imagen E): A = Ventana lateral (cancela) de San Juan de Baños de Cerrato (Palencia, 661); B = Mirador de Daraxa (Alhambra de Granada, s. XIV). Haz una comparación integrada.",
        """• Semejanza: Ambos son vanos/aberturas arquitectónicas enmarcadas por arco y dotadas de decoración geométrica y vegetal que filtra la luz hacia el interior.
• Escala, luz y relación con el exterior: Mientras que la ventana visigoda (A) es de tamaño reducido, sobria y cerrada por una cancela de piedra maciza (iglesia de forma y construcción pesada), el Mirador granadino (B) es un espacio luminoso concebido para contemplar el jardín exterior e incorporar el paisaje.
• Lenguaje ornamental y vocabulario técnico: A diferencia del sencillo bajorrelieve geométrico y floral en piedra de A, B combina un zócalo geométrico, una ventana dividida por una esbelta columna (ajimez), delicado ataurique floral, compleja caligrafía decorativa árabe y un arco coronado por almocárabes (adornos de estalactita en estuco).
• Conclusión sintética: El contraste evidencia la sobriedad maciza en piedra visigoda frente a la ligereza, sensualidad y profusión ornamental (ataurique, caligrafía, almocárabes) del arte nazarí.""",
        "/media/span321_t3_cmp_E.png",
        ["tema3", "comparacion", "parte3", "imagen", "arquitectura"],
    ),
]

DECK4_NEW_IMAGE = (
    "COMPARAR (Imagen Oficial PPT Diapo 221): Izquierda/Centro = Puerta del Mihrab de la Mezquita de Córdoba (Al-Hakam II, s. X) + Capitel del Generalife (s. XIV); Derecha = Interior y capitel de San Juan de Baños de Cerrato (Recesvinto, 661). Haz una comparación integrada.",
    """• Identificación y puente común: Esta lámina oficial del PPT contrapone el arco de herradura y el capitel en ambos estilos. Tanto el Mihrab de Córdoba como San Juan de Baños emplean el arco de herradura sobre columnas con capiteles (en San Juan de Baños ya se percibe el cierre del arco sobre las columnas que dará lugar al arco de herradura).
• Tratamiento del arco y del muro: Mientras que San Juan de Baños (derecha abajo) muestra muros desnudos de piedra pesada, luz tenue y arcos de herradura sobrios sin recubrimiento, el Mihrab de Córdoba (izquierda) enmarca el arco de herradura con un alfiz, lo recubre de mosaico polícromo, arabescos, filigranas y escritura árabe cúfica, y lo corona con arcos lobulados ornamentales.
• Comparación de capiteles (arriba): Frente al capitel visigodo de piedra (arriba derecha), toscamente labrado en bajorrelieve geométrico y vegetal, el capitel del Generalife (arriba centro, pirámide invertida) exhibe una filigrana finísima de lacerías, estrías y caligrafía árabe («No hay más Dios que Alá»).
• Conclusión sintética: Aunque el arte islámico hereda la estructura del arco de herradura visigodo, reemplaza la pesadez austera de la piedra por la policromía, la caligrafía sagrada y la delicadeza ornamental continua.""",
    "/media/span321_t3_cmp_F_slide221.png",
    ["tema3", "comparacion", "parte3", "imagen", "diapo-221", "prioridad-alta"],
)

DECK4_MERGE_AXES = [
    (
        "ac1778c6",  # #056 (REVIEWED - FSRS intact!)
        "COMPARAR (Eje 1 · Estética e influencias): Contrasta los rasgos estéticos generales y las influencias culturales del arte visigodo y del arte musulmán.",
        """• Influencias culturales:
  - Visigodo: continuación de la tradición romana (planta latina) y bizantina (planta cuadrada abovedada), más el arco de herradura de origen oriental.
  - Musulmán (hispanoárabe): síntesis cosmopolita de influencias bizantina, persa, india y china combinadas con motivos occidentales (como el arco de herradura visigodo).
• Rasgos estéticos generales:
  - Visigodo: carácter pesado en forma y construcción, austero, monocromo (piedra), con adornos geométricos o florales toscamente labrados (incluso sus joyas ricas pueden ofrecer un aspecto basto y primitivo).
  - Musulmán: detalle, delicadeza, sensualidad, decoración polícroma, entrelazamiento decorativo, juego espacial arquitectónico, caligrafía decorativa y dibujos geométricos y florales (NUNCA realismo ni figurativismo).
• Frase comparativa modelo: «Mientras que el arte visigodo se caracteriza por la pesadez constructiva y la sobriedad geométrica en piedra, el arte musulmán privilegia la delicadeza, la policromía y el juego espacial.»""",
        ["tema3", "comparacion", "parte3", "eje-comparativo", "estetica"],
    ),
    (
        "bf8e429c",  # #028
        "COMPARAR (Eje 2 · Arcos y bóvedas): Compara el uso del arco de herradura y la evolución de arcos y bóvedas en el arte visigodo y en el musulmán.",
        """• Rasgo compartido (continuidad): El arco de herradura (de origen oriental, NO griego) es común a ambos estilos; los árabes lo heredan de la arquitectura visigoda (la Mezquita de Córdoba se levantó sobre una iglesia visigoda).
• Evolución de los arcos:
  - Visigodo: arco de herradura sencillo en piedra (incipiente cierre sobre columnas en San Juan de Baños, 661; plenamente definido en San Pedro de la Nave, 691).
  - Musulmán: lo enriquece y diversifica enormemente —arcos de herradura policromos de influencia marroquí enmarcados en alfiz (Medina az-Zahra), arcos superpuestos, lobulados ornamentales y entrecruzados (Mezquita de Córdoba, ampliación de Al-Hakam II, 961–976), y arcos mixtilíneos entrelazados que forman rombos en época almohade (La Giralda, 1172).
• Cubiertas y bóvedas:
  - Visigodo: techo de madera (planta latina) o techo abovedado sobrio (planta bizantina).
  - Musulmán: originales bóvedas de nervios gruesos que no se cruzan en el centro dejando un espacio geométrico (Mezquita de Córdoba, s. X, con corona caligráfica en el mihrab) y cúpulas de mocárabes/almocárabes en estrella de 8 puntas con 16 ventanas de celosías (Sala de los Abencerrajes, Alhambra).""",
        ["tema3", "comparacion", "parte3", "eje-comparativo", "arquitectura"],
    ),
    (
        "49f19e2d",  # #029
        "COMPARAR (Eje 3 · Materiales y muros): Compara los materiales de construcción, las técnicas y el acabado de muros en la arquitectura visigoda y la musulmana.",
        """• Materiales constructivos:
  - Visigodo: piedra maciza (sillar pesado) combinada con techos de madera en iglesias de planta latina.
  - Musulmán: materiales blandos —ladrillo, azulejos y yeso— elegidos expresamente porque en ellos es mucho más fácil inscribir los adornos.
• Acabado de los muros y soporte ornamental:
  - Visigodo: muros austeros de piedra desnuda con decoración puntual en frisos, pilastras, capiteles y cancelas de piedra, labrados toscamente en bajorrelieve.
  - Musulmán: muros interiores totalmente recubiertos de azulejos (zócalos) y yeserías con ataurique (estuco policromado), arcos encuadrados en un alfiz (marco rectangular) y cubrición de azulejos dorados incluso en exteriores (Torre del Oro).
• Contraste clave: El arquitecto visigodo talla la piedra pesada; el musulmán reviste y modela el yeso, el ladrillo y el azulejo para crear superficies vibrantes y policromas.""",
        ["tema3", "comparacion", "parte3", "eje-comparativo", "materiales"],
    ),
    (
        "24ee99cb",  # #026
        "COMPARAR (Eje 4 · Escultura, iconografía y figuras humanas): Contrasta el papel de la escultura y la representación figurativa en el arte visigodo y el musulmán.",
        """• Semejanza: Ambos estilos subordinan la ornamentación a la arquitectura y tienen un fuerte carácter decorativo basado en motivos geométricos y vegetales.
• Presencia vs. prohibición de figuras humanas:
  - Visigodo: no desarrolla escultura independiente (o no se conserva), sino ligada a pilastras, frisos y capiteles. Aunque es sobre todo geométrica y vegetal (cruces, cruz laureada = símbolo de victoria, rosetas, círculos, hojas y zarcillos), SÍ admite figuras humanas esquemáticas y escenas bíblicas narrativas (ej. el sacrificio de Abraham y Daniel en la cueva de los leones en los capiteles de San Pedro de la Nave).
  - Musulmán: prohibición religiosa de representar figuras humanas → despliega arabescos (motivos florales estilizados o ataurique, geométricos y caligrafía decorativa cúfica). En artes decorativas aparecen animales estilizados (gacela, pavo real). Única excepción pictórica: los frescos caballerescos de la Sala de los Reyes de la Alhambra (1395–1410), obra probable de un artista cristiano.
• Contraste clave: Lo visigodo combina geometría y narración bíblica cristiana; lo musulmán sustituye la figura humana por la caligrafía y el arabesco.""",
        ["tema3", "comparacion", "parte3", "eje-comparativo", "iconografia"],
    ),
    (
        "1a43c4d0",  # #032
        "COMPARAR (Eje 5 · Función, plantas, exteriores e integración de la naturaleza): Contrasta los tipos de edificios y la concepción espacial visigoda y musulmana.",
        """• Función principal:
  - Visigodo: casi exclusivamente religioso (pequeñas iglesias rurales y ofrendas votivas a la Iglesia).
  - Musulmán: tanto religioso (mezquitas con mihrab y alminares/torres) como civil y palaciego (ciudad-palacio de Medina az-Zahra, Alhambra, palacete de descanso del Generalife, fortificaciones como la Torre del Oro).
• Plantas y relación exterior–interior:
  - Visigodo: iglesias de planta latina/romana (nave central + transepto que forman el crucero; techo de madera) o planta bizantina cuadrada (techo abovedado); exteriores e interiores pesados, cerrados, oscuros y con ventanas pequeñas (cancelas).
  - Musulmán: exteriores sobrios o de aspecto militar (Mezquita de Córdoba, Alcazaba de la Alhambra) que desaparecen al entrar en interiores luminosos, diáfanos y policromos. Además, integran conscientemente el paisaje, los jardines y el agua mediante albercas, fuentes y conductos hidráulicos (Salón Real de Medina az-Zahra, Patio de los Arrayanes, Patio de los Leones con dos baldaquinos y esbeltas columnas, Generalife).""",
        ["tema3", "comparacion", "parte3", "eje-comparativo", "espacio"],
    ),
    (
        "60f8c835",  # #054
        "COMPARAR (Eje 6 · Monumentos clave y cronología): Mapa comparado de los principales monumentos visigodos (s. VII) frente a las tres épocas de la arquitectura hispanoárabe.",
        """• Arquitectura visigoda (siglo VII, solo iglesias):
  - San Juan de Baños de Cerrato (Palencia, h. 661, reinado de Recesvinto): pesada, bajorrelieve geométrico, arcos que cierran sobre columnas, ventanas con cancelas de piedra.
  - Santa María de Quintanilla de las Viñas (Burgos, s. VII): nave central y capillas con notables frisos labrados en piedra.
  - San Pedro de la Nave (El Campillo, Zamora, 691; trasladada en 1934 por un pantano): arco de herradura y capiteles con escenas religiosas.
• Arquitectura hispanoárabe (3 épocas, religiosa + civil):
  - Época Califal (ss. VIII–X): Mezquita de Córdoba (785 por Abderramán I hasta fines s. X / Al-Hakam II; destinada a ser la nueva Meca; bosque de columnas, arcos superpuestos/entrecruzados, mihrab) y Medina az-Zahra (936–966, Abderramán III, 10.000 trabajadores, capiteles de avispero, ataurique).
  - Época Almohade (ss. XI–XII, Sevilla capital): La Giralda (h. 1172, torre de mezquita con arcos mixtilíneos en rombos; campanario de Hernán Ruiz, 1564) y Torre del Oro (defensa del Guadalquivir, quizá con azulejos dorados).
  - Época Granadina / Nazarí (ss. XIII–XIV): La Alhambra (Alcazaba iniciada por Mohamed I en 1238; palacios del s. XIV por Yusuf I y Mohamed V: Partal/Sala de la Barca, Patio de los Arrayanes, Patio de los Leones, Mirador de Daraxa, Sala de los Abencerrajes, Sala de los Reyes) y El Generalife (fines XIII–principios XIV, palacete con jardines y técnica hidráulica).""",
        ["tema3", "comparacion", "parte3", "eje-comparativo", "monumentos"],
    ),
    (
        "dc9639b7",  # #043
        "COMPARAR (Eje 7 · Artes suntuarias y decorativas): Compara la orfebrería visigoda con las artes decorativas hispanoárabes.",
        """• Semejanza: Ambas culturas concedieron enorme importancia a las artes suntuarias/menores de lujo, con uso de materiales preciosos y gusto por el adorno minucioso.
• Orfebrería visigoda:
  - Gran tradición germánica en oro y piedras preciosas (cruces, vasos, collares, cinturones, fíbulas/hebillas en forma de águila para adorno personal; joyas de Puente Genil de aspecto a veces basto y primitivo).
  - Obra cumbre: Tesoro de Guarrazar (Toledo, hallado en 1859, ss. VI–VII), con cruces pectorales y coronas votivas (ofrendas suspendidas sobre el altar tras coronar al rey), destacando la Corona de Recesvinto (649–672, letras colgantes con esmeraldas, zafiros y perlas: obra más importante del periodo).
• Artes decorativas hispanoárabes (junto a la arquitectura, sus artes más importantes):
  - Mayor variedad de soportes y técnicas refinadas: marfil (Bote de Zamora), alfarería/cerámica («fajjár», Jarrón de las gacelas de Granada, s. XV), taraceado (incrustar madera, concha, nácar, marfil o metal en madera), acero damasquinado (oro y plata insertados en acero imitando sedas de Damasco), cuero cordobés repujado, arqueta de madera y plata (Gerona, s. XIII) y tejidos nazaríes.
  - Motivos frecuentes de influencia persa: la gacela (mujer amada en poesía) y el pavo real, con desdoblamiento simétrico sobre un eje central.""",
        ["tema3", "comparacion", "parte3", "eje-comparativo", "artes-decorativas"],
    ),
    (
        "8fe8cb9a",  # #060
        "COMPARAR (Eje 8 · Glosario técnico emparejado sin diccionario): Define los términos clave visigodos frente a los hispanoárabes para describir imágenes en Parte III.",
        """• Vocabulario técnico VISIGODO:
  - Planta latina vs. planta bizantina: cruz con techo de madera (cruce de nave central y transepto = crucero) vs. planta cuadrada con techo abovedado.
  - Pilastra: pilar o columna de base cuadrangular adosado a un muro.
  - Cancela: celosía/placa de piedra calada con motivos geométricos y florales que cubre ventanas reducidas.
  - Cruz laureada (con laura): cruz rodeada de corona de laurel, símbolo de victoria (NO arriano).
  - Corona votiva / fíbula: corona real ofrecida y suspendida sobre el altar / hebilla de adorno personal en forma de águila.
• Vocabulario técnico MUSULMÁN (HISPANOÁRABE):
  - Alfiz: moldura o marco rectangular que encuadra un arco.
  - Ajimez: ventana o puerta doble dividida por una columna central.
  - Arabesco / ataurique: decoración oriental floral, geométrica y caligráfica / motivos florales muy estilizados sobre yeso (yeserías).
  - Capitel de avispero (trepanado): derivado del corintio griego con ranuras circulares profundas.
  - Mihrab / escritura cúfica (kufi): nicho que indica la dirección de la Meca / caligrafía árabe decorativa.
  - Almocárabes: adornos en forma de estalactita (estuco policromado) en arcos y bóvedas.""",
        ["tema3", "comparacion", "parte3", "vocabulario", "nivel-300"],
    ),
]

DECK4_NEW_METHOD = (
    "METODOLOGÍA PARTE III (20%): ¿Cómo redactar una comparación integrada con imágenes de arte visigodo y musulmán (EVITANDO un listado de dos estilos separados)?",
    """• Advertencia literal de la profesora: «Es una COMPARACIÓN, no un listado de dos estilos separados.»
• Estructura ganadora en 4 párrafos breves (15–20 min):
  1. Identificación y tesis (2–3 líneas): Nombra ambas obras/estilos, su época y función, y plantea el eje central (continuidad del arco de herradura frente a la transformación estética).
  2. Eje 1 — Espacio, arcos y materiales (alternando A y B en CADA frase): «Al igual que [A], [B] utiliza el arco de herradura; sin embargo, mientras que [A] lo talla en piedra pesada y austera, [B] recurre a materiales blandos como yeso y ladrillo con arcos policromos enmarcados en alfiz.»
  3. Eje 2 — Decoración, iconografía y luz/naturaleza (describiendo lo que SE VE en la imagen): «A diferencia de la escultura visigoda, que admite figuras humanas esquemáticas y bajorrelieves geométricos toscos, la obra islámica evita la figura humana y cubre las superficies de ataurique, caligrafía cúfica y almocárabes.»
  4. Conclusión sintética (2 líneas): Resume el sentido global del contraste (austeridad religiosa maciza en piedra vs. delicadeza, policromía, sensualidad y juego espacial).
• Conectores comparativos imprescindibles (nivel 300):
  - Semejanza: «al igual que», «ambos comparten», «tanto X como Y», «hereda de».
  - Contraste: «mientras que», «a diferencia de», «en contraste con», «frente a», «por el contrario», «en cambio», «sin embargo».""",
    ["tema3", "comparacion", "parte3", "metodologia", "nivel-300"],
)

# ==============================================================================
# DECK 5: 5 · Preguntas cortas (30%) -> 31 HIGH-YIELD PPT SHORT-ANSWER CARDS
# ==============================================================================

DECK5_1_INTRO = [
    (
        "d46f365a",  # #084 (REVIEWED - FSRS intact)
        "¿Qué siglos abarca la Edad Media y qué acontecimientos concretos marcan su inicio y su final en Europa y en la Península Ibérica?",
        """• Cronología general: Del siglo V al siglo XV.
• Inicio (s. V): Invasión de los bárbaros del Imperio romano (en 409 en Hispania).
• Final (s. XV):
  - En Europa/Oriente: los turcos toman Constantinopla.
  - En la Península Ibérica: en 1492, los Reyes Católicos toman Granada, el último reino árabe en la Península.""",
        ["tema3", "corta", "introduccion", "cronologia"],
        False,
    ),
    (
        "0afdfc34",  # #085 (KEEP)
        None,
        None,
        ["tema3", "corta", "introduccion", "periodos"],
        True,
    ),
    (
        "b92dfb3c",  # #082 (MERGE)
        "¿Continúa la Reconquista la tradición visigótica y qué particularidad tiene el papel de la Iglesia respecto al resto de Europa?",
        """• Tradición visigótica: NO se continúa la tradición visigótica; se crea algo nuevo.
• Papel de la Iglesia: La importancia de la Iglesia y la religión cristiana es mayor que en el resto de Europa, especialmente en dos ámbitos:
  1. En la organización.
  2. En la educación.""",
        ["tema3", "corta", "introduccion", "reconquista"],
        False,
    ),
    (
        "ba06413d",  # #089 (MERGE)
        "¿Quiénes eran los bárbaros, qué grupos los componían (en especial los germanos) y qué doble política mantuvo Roma con ellos?",
        """• Quiénes eran: Tribus nómadas que vivían en las fronteras del Imperio romano y suponían una continua amenaza.
• Principales grupos: Eslavos, búlgaros, magiares y germanos.
  - Los germanos eran los más temidos y se dividían en francos, godos, sajones, alemanes, vándalos...
• Doble política de Roma:
  1. Lucha abierta.
  2. Alianzas militares: los bárbaros defendían los territorios que se les asignaban dentro del Imperio.""",
        ["tema3", "corta", "barbaros", "roma"],
        False,
    ),
    (
        "ff8ceddc",  # #097 (MERGE)
        "¿Qué ocurre en el siglo IV con las provincias occidentales y orientales del Imperio romano (Bizancio) y qué papel asume la Iglesia?",
        """• Siglo IV: Los bárbaros aprovechan la debilidad del Imperio (saqueos, invasiones, ocupaciones).
• Traslado de la capital (330 d.C.): La capital del Imperio se traslada a Constantinopla (antes llamada Bizancio; NO Roma).
• Destino distinto de las dos mitades:
  - Provincias orientales (Imperio bizantino): serán independientes hasta el siglo XV (cuando pasan a ser parte del imperio turco).
  - Provincias occidentales: van cayendo → Europa se convierte en un conglomerado de distintos pueblos bárbaros.
• Papel de la Iglesia: Actúa como árbitro entre los bárbaros y la antigua sociedad romana e intenta mantener el orden.""",
        ["tema3", "corta", "barbaros", "bizancio", "iglesia"],
        False,
    ),
    (
        "22148757",  # #078 (REVIEWED - FSRS intact; reframed from Kahoot-only to PPT Slide 17!)
        "¿En qué año se produce la invasión bárbara de Hispania y dónde se asientan (y qué ocurre con) los cuatro pueblos bárbaros principales?",
        """• Invasión de Hispania: Año 409.
• Los cuatro pueblos bárbaros principales (Diapo 17):
  1. Suevos (Galicia): primero fueron aliados de Roma, luego independientes hasta el s. VI, cuando fueron anexionados por los visigodos.
  2. Vándalos (zona meridional): destructores; acabaron desplazándose hacia África.
  3. Alanos (centro y sureste): luego se marcharon a África.
  4. Visigodos (Meseta central): llegan en el siglo V (416) y consolidan su dominio peninsular.""",
        ["tema3", "corta", "barbaros", "hispania"],
        False,
    ),
]

DECK5_2_VISIGODOS = [
    (
        "cfc5e717",  # #121 (MERGE)
        "¿Quiénes eran los visigodos, qué relación tenían con Roma y cómo llegan a la Galia y la Tarraconense (siglos IV–V)?",
        """• Origen: Los godos eran un pueblo germano dividido en dos ramas: ostrogodos y visigodos.
• Relación con Roma: Eran federados de Roma en la defensa de sus fronteras.
• Siglo IV: Emigran hacia el Oeste empujados por los hunos y se convierten al cristianismo arriano (oriental).
• Siglo V: Se asientan como nación en la Galia y la Provincia Tarraconense como aliados de Roma, bajo el liderazgo de Ataúlfo.""",
        ["tema3", "corta", "visigodos", "origen"],
        False,
    ),
    (
        "ed26d836",  # #105 (MERGE)
        "¿Cuánto duró la Hispania visigoda y cuáles fueron sus tres fases históricas?",
        """• Duración: Del siglo V (414) al siglo VIII (cuando don Rodrigo es derrotado por los árabes).
• Tres fases:
  1. Dependencia de Roma (siglo V).
  2. Hegemonía visigoda (siglos V–VI).
  3. Asimilación / integración: visigodos + hispanorromanos bajo el cristianismo (siglos VI–VII).""",
        ["tema3", "corta", "visigodos", "fases"],
        False,
    ),
    (
        "bbd223bc",  # #119 (MERGE)
        "¿Cómo se organizaba la sociedad visigoda en las fases 1 y 2 y cuáles fueron sus capitales?",
        """• Sociedad doble: En las fases 1 y 2 no buscaban la asimilación con los hispanorromanos; tenían intereses distintos y una sociedad doble con sistemas jurídicos distintos.
• Control visigodo: Controlaban el gobierno, las propiedades territoriales y los funcionarios civiles y eclesiásticos.
• Capitales: Primero Tolosa (en Francia) y después Toledo (siglo VI).""",
        ["tema3", "corta", "visigodos", "sociedad"],
        False,
    ),
    (
        "3bc2f27c",  # #099 (MERGE)
        "¿Qué papel desempeñaron Leovigildo y Recaredo en el proceso de unificación hispanovisigoda?",
        """• Leovigildo:
  - Quiere unificar al pueblo visigodo y al hispanorromano.
  - Impone el arrianismo, sin éxito.
  - Vence a los suevos (anexión de Galicia).
• Recaredo:
  - Se convierte al catolicismo (NO siguió en el arrianismo), lo que representa la victoria del catolicismo, la religión de la mayoría de los hispanorromanos.
  - Consecuencias: impulso del elemento hispanorromano (más culto) y colaboración política con la Iglesia (Concilios).""",
        ["tema3", "corta", "visigodos", "reyes", "unificacion"],
        False,
    ),
    (
        "56e872b3",  # #111 (MERGE)
        "¿Qué cambió y qué se mantuvo en Hispania con los visigodos, y por qué?",
        """• Lo que cambió: Solo las estructuras políticas.
• Lo que se mantuvo: La estructura social y económica hispanorromana (aunque con matices).
• Razón: Cuando los visigodos llegan a Hispania ya estaban muy romanizados —llevaban muchos años en contacto con Roma y habían adoptado muchas costumbres romanas.""",
        ["tema3", "corta", "visigodos", "romanizacion"],
        False,
    ),
    (
        "a6d8a9ea",  # #103 (MERGE)
        "¿Cómo funcionaba la monarquía visigoda (sucesión, carácter, aula regia e influencia de los obispos)?",
        """• Sucesión: Era una monarquía electiva (NO hereditaria): primero votaban los visigodos y, más tarde, también los obispos hispanorromanos.
• Carácter y gobierno: Monarquía de carácter absoluto, pero con ayuda del aula regia (formada por el rey, los nobles y los obispos hispanovisigodos).
• Influencia creciente de los obispos: Como consecuencia de la cristianización, la monarquía estaba cada vez más influida por los obispos.""",
        ["tema3", "corta", "visigodos", "monarquia", "aula-regia"],
        False,
    ),
    (
        "2edc2a9c",  # #110 (KEEP)
        None,
        None,
        ["tema3", "corta", "visigodos", "concilios"],
        True,
    ),
    (
        "0e53c135",  # #107 (MERGE)
        "¿Qué papel desempeñó la Iglesia en la Hispania visigoda, qué estructura tenía y qué figura destacada cita el PowerPoint?",
        """• Representación y estructura: Representó a los hispanorromanos y la herencia romana, con una estructura jerárquica (como la romana).
• Función integradora: Facilitó que los visigodos asimilaran los modos hispanorromanos en tres ámbitos:
  1. Lengua.
  2. Religión.
  3. Cultura.
• Figura destacada: San Isidoro de Sevilla (obispo).""",
        ["tema3", "corta", "visigodos", "iglesia"],
        False,
    ),
]

DECK5_3_ARABES = [
    (
        "9236d102",  # #129 (REVIEWED - FSRS intact)
        "¿Cómo se divide la Península tras la invasión árabe, qué siglos corresponden al predominio árabe y cristiano, qué región controlaron más tiempo y qué legado queda hoy?",
        """• División: España se divide en Península árabe (o musulmana) y Península cristiana, con proporciones variables según el siglo:
  - Siglos VIII–X: Predominio árabe (13 generaciones).
  - Siglos X–XIV: Predominio cristiano.
• Zona de mayor duración: Andalucía es la zona que los árabes controlarán durante más tiempo.
• Legado actual: Sobreviven muchos elementos culturales y de personalidad árabes en la España y los españoles actuales.""",
        ["tema3", "corta", "arabes", "predominio"],
        False,
    ),
    (
        "9d7dacef",  # #130 (REVIEWED - FSRS intact)
        "¿Qué pueblos invaden la Península en 711, por qué ocurrió (¿fue planeada?), cuánto duró la conquista y hasta dónde llegaron?",
        """• Invasores y contexto: Invaden árabes y bereberes (entrada de Tarik) durante una guerra civil entre los visigodos (los hijos del rey Witiza frente a don Rodrigo).
• ¿Fue planeada?: NO; fue el resultado de la alianza de los árabes con una facción visigoda (los hijos de Witiza).
• Duración y límite: La Península se conquistó en un periodo muy corto (pocos meses, NO varios siglos), aunque no pudieron pasar de Francia.""",
        ["tema3", "corta", "arabes", "invasion-711"],
        False,
    ),
    (
        "1c7fe7e6",  # #132 (KEEP)
        None,
        None,
        ["tema3", "corta", "arabes", "fases"],
        True,
    ),
    (
        "1cf79e0b",  # #123 (MERGE)
        "¿Qué caracteriza al Emirato dependiente (711–756) y qué diferencia hay entre emir (emirato) y califa?",
        """• Emirato dependiente (711–756): Al-Ándalus formaba parte del Imperio Árabe y su gobernador dependía del Califa de Damasco.
• Emir / Emirato: Emir equivale a caudillo sarraceno; emirato es el territorio gobernado por un caudillo árabe.
• Califa: Título de príncipe sarraceno que ejerce a la vez poder religioso y civil (como Mahoma).""",
        ["tema3", "corta", "arabes", "emirato-dependiente"],
        False,
    ),
    (
        "3448cafe",  # #133 (MERGE)
        "¿Qué caracteriza al Emirato independiente (756–912): líder, dinastía, capital, atractivo cultural y sus dos problemas principales?",
        """• Líder, dinastía y capital: Abderramán, príncipe de la dinastía Omeya, es reconocido como emir independiente (frente al Imperio Abasida); capital en Córdoba.
• Atractivo cultural: Superioridad cultural respecto a los hispanovisigodos; la cultura oriental resultaba de gran atractivo para los habitantes de la Península (hispanomusulmanes).
• Dos problemas principales:
  1. Comienza la presión de los reinos cristianos.
  2. Confrontación entre árabes e hispanomusulmanes.""",
        ["tema3", "corta", "arabes", "emirato-independiente"],
        False,
    ),
    (
        "6b7bf9d9",  # #127 (MERGE)
        "¿Qué caracteriza al Califato de Córdoba (siglos X–XI): líderes, significado político, expansión e importancia de Córdoba?",
        """• Significado político: Con Abderramán III se establece un califato independiente de la autoridad de Bagdad y se crea un concepto nacionalista hispanomusulmán.
• Expansión territorial: Se amplía el territorio, especialmente bajo Almanzor (siglo X).
• Importancia de Córdoba: Se convierte en la ciudad más rica e importante de Europa durante gran parte de la Edad Media.""",
        ["tema3", "corta", "arabes", "califato"],
        False,
    ),
    (
        "01f6b709",  # #131 (KEEP)
        None,
        None,
        ["tema3", "corta", "arabes", "taifas"],
        True,
    ),
    (
        "40199369",  # #125 (MERGE)
        "¿Qué fueron las invasiones africanas (siglos XI–XII), qué tres tribus participaron y cómo fueron derrotadas?",
        """• Origen: Algunos reinos taifas se aliaron con tribus islámicas africanas frente a los cristianos.
• Tres tribus africanas:
  1. Almorávides (bereberes).
  2. Almohades.
  3. Benimerines (aliados del Reino de Granada).
• Derrota definitiva (1340): Los cristianos derrotaron a las tribus africanas en la Batalla del Salado (1340), lo que conllevó la toma de Gibraltar y el abandono de la Península por estas tribus.""",
        ["tema3", "corta", "arabes", "invasiones-africanas"],
        False,
    ),
    (
        "e5eb23fc",  # #138 (MERGE)
        "¿Qué dinastía gobernó el Reino de Granada (1231–1492), qué príncipe destaca y cómo llega a su fin?",
        """• Dinastía y cronología: Dinastía nazarí, de 1231 a 1492 (siglos XIII–XIV/XV).
• Príncipe destacado: Boabdil (Boaddil), durante cuyo periodo el reino conservó gran riqueza y cultura.
• Final: En 1492, los Reyes Católicos conquistan Granada, último reino árabe en la Península.""",
        ["tema3", "corta", "arabes", "granada"],
        False,
    ),
]

DECK5_4_CIV = [
    (
        "5e92bff4",  # #147 (REVIEWED - FSRS intact)
        "¿Qué carácter económico y comercial tuvo la civilización árabe e hispanoárabe, qué productos comercializaba y qué difundió el comercio?",
        """• Carácter: Urbano y económico (NO rural): grandes ciudades (Bagdad, Damasco, Cairo, Alejandría), ideales de riqueza, lujo y bienestar, burguesía numerosa, artesanía y comercio.
• Productos comerciales:
  - Mundo árabe: papel, pólvora, seda, cristal...
  - Al-Ándalus (comercio hasta con Oriente y los países cristianos): seda, cuero, cerámica, plata, vidrio...
• Impacto cultural y científico: El comercio permitió la propagación de adelantos científicos y técnicos llegados de Oriente a Iberia; desde el siglo X, Al-Ándalus fue el punto de referencia cultural y científico de todo Occidente.""",
        ["tema3", "corta", "civilizacion", "economia", "comercio"],
        False,
    ),
    (
        "09dcc41d",  # #145 (MERGE)
        "¿Cuál era el fundamento social de Al-Ándalus, quiénes eran los muladíes, por qué se convirtieron y por qué Córdoba fue centro de Occidente?",
        """• Fundamento social: Árabes e hispanovisigodos (muy numerosos), siguiendo las formas de la sociedad árabe de Oriente (Damasco y Bagdad).
• Muladíes y causas de conversión: Hispanovisigodos e hispanorromanos que aceptaron fácilmente la cultura árabe (lengua, costumbres y religión) debido a las ventajas económicas y sociopolíticas y al atractivo de una cultura superior.
• Córdoba, centro occidental: Junto con otras ciudades de Al-Ándalus, sobrepasaba el nivel cultural y científico de la Europa cristiana; todos los reinos cristianos (ibéricos y europeos) acudían allí a buscar arquitectos, médicos, cantantes, etc.""",
        ["tema3", "corta", "civilizacion", "sociedad", "muladies"],
        False,
    ),
    (
        "958a9848",  # #148 (MERGE)
        "¿Por qué fue tan importante el árabe como lengua cultural y qué ciencias y avances exactos/experimentales desarrollaron los árabes?",
        """• El árabe como lengua oficial cultural:
  - Permitía una expresión poética refinada (versificación).
  - Permitía formulaciones abstractas, filosóficas y científicas.
  - Vehículo para traducir y comentar textos griegos e indios de filosofía y matemáticas (poniendo las bases de las ciencias modernas en Europa).
• Ciencias exactas y experimentales (base del desarrollo científico europeo a partir del s. XII):
  - Disciplinas: aritmética, geometría, astronomía, medicina, química, física, farmacología...
  - Avances destacados en el PPT: desarrollo del sistema decimal y destilación.""",
        ["tema3", "corta", "civilizacion", "ciencia", "lengua"],
        False,
    ),
    (
        "b7b15125",  # #156 (MERGE)
        "¿Cómo evolucionó la poesía hispanoárabe desde sus orígenes hasta el siglo XI (temas, características y formas)?",
        """• Etapa inicial (continuación árabe tradicional): Temas del desierto, el nomadismo y la guerra; imágenes de dunas, palmeras, caballos y camellos.
• Evolución: Más tarde se aúna la sobriedad occidental.
• A partir del siglo XI (gran esplendor; poeta destacado en el PPT: Ibn Zaydún):
  - Características: virtuosismo formal, división en estrofas y rimas.
  - Poemas bilingües: moaxajas, cuya parte en romance —la jarcha (en grafía árabe)— es el primer testimonio escrito en lengua romance.""",
        ["tema3", "corta", "literatura", "poesia"],
        False,
    ),
    (
        "1c7e08d5",  # #152 (KEEP)
        None,
        None,
        ["tema3", "corta", "literatura", "prosa"],
        True,
    ),
    (
        "62bc9302",  # #155 (REWRITE - closes Slide 223 gap!)
        "¿Cuáles son los rasgos principales del Islam en Al-Ándalus, cuál fue su actitud hacia la pluralidad religiosa y qué excepciones señala el PowerPoint?",
        """• Rasgos del Islam (religión oficial del Imperio, Diapo 223):
  - Monoteísmo.
  - Conjunto de prácticas religiosas.
  - No aboga por el abandono ni de las riquezas ni de los placeres.
• Actitud ante otras religiones: Respeto por la pluralidad religiosa, siempre que se respetara el Islam y a cambio de tributos.
• Excepciones: La época de las tribus africanas —almorávides y benimerines (y el fanatismo religioso de almorávides y almohades, por el cual Averroes fue desterrado en el s. XII).""",
        ["tema3", "corta", "religion", "islam"],
        False,
    ),
    (
        "85c5b3f5",  # #159 (REWRITE - Slide 224 nuances)
        "¿Qué actitud adoptaron los mozárabes hacia el Islam, qué consecuencia tuvo, cómo varió su número y de qué siglo se conservan sus textos?",
        """• Actitud hacia el Islam y consecuencia: Mantuvieron una actitud hostil hacia el Islam (consideraban a Mahoma el Anticristo), lo cual desencadenó persecuciones.
• Evolución demográfica: Aumentaron en número a medida que avanzaba la Reconquista.
• Cultura y textos: Su cultura decayó rápidamente en territorio musulmán; el siglo IX es la época de los textos mozárabes conservados.""",
        ["tema3", "corta", "religion", "mozarabes"],
        False,
    ),
    (
        "06eb87b9",  # #150 (MERGE)
        "¿Cómo evolucionó la situación de los judíos en Hispania desde Roma hasta Al-Ándalus y qué siglo marcó su edad de oro?",
        """• Llegada: Llegan a Hispania con los romanos.
• Periodo visigodo: Inicialmente minoría rica y comercialmente activa; en el periodo visigodo cristiano sufren dura persecución → por ello apoyan la invasión árabe.
• Periodo árabe: Se integran rápidamente en la sociedad, el comercio y la política (embajadores, consejeros, ministros). Viven en las juderías (barrios propios), ejercen libremente su religión y se gobiernan por sus leyes y preceptos tradicionales.
• Siglo X: Siglo de oro de la cultura judía sefardita en España (y destacada labor traductora de textos árabes para la ciencia y filosofía europeas).""",
        ["tema3", "corta", "religion", "judios"],
        False,
    ),
]


# All 97 card prefixes to archive non-destructively (suspended=1, priority=10)
ARCHIVE_PREFIXES = [
    # Deck 3 misallocated art-only essays (2)
    "9aecec1e", "e56f5d2b",
    # Deck 4 isolated single-style art cards (38)
    "058626be", "3efc08d5", "8e7945ec", "9b99dbe8", "9c66d512", "cf7e4e9e",
    "21d8f4b6", "8bdab095", "d39f1d5a", "f4a071a8", "182ce9d2", "28e16255",
    "52af205a", "5fc5d540", "6244b280", "f12ad513", "29109ded", "45fb8c8a",
    "5dad3b27", "967e937a", "12a9d84c", "51b94335", "590a7d46", "b7c7ccd9",
    "eebe71c1", "ef5b7f0c", "ef7618be", "efe5d739", "1d4634bb", "21a53fa1",
    "35c4e8a8", "3a301490", "3cce8f70", "47529c23", "8d08badb", "a23e18d7",
    "aa2e1e85", "b45a01db",
    # Deck 5.1 duplicates & merged micro-facts (16)
    "12fcf729", "16eeb146", "53d58f95", "71ada4ef", "a61138ed", "c45e8134",
    "39cc4a36", "4821601f", "75bbb50b", "f4ded96c", "f53e2dd7", "14994bb7",
    "246cad7d", "c1740063", "d848f9a5", "dc9ada35",
    # Deck 5.2 duplicates & merged micro-facts (16)
    "34e66909", "6ca160e5", "78eb1a62", "8e4455c6", "b3c772ee", "01f74925",
    "10bbd5c3", "1c1b7116", "598d482d", "5c7a1852", "cc894b88", "05acd63d",
    "8547a55b", "85663510", "b56b720e", "c4d0eb58",
    # Deck 5.3 out-of-scope (#122), duplicate (#143), & merged micro-facts (14)
    "1a09b6eb", "3586ec9b", "58616a28", "7f17bbe8", "6498635e", "7d092b12",
    "a908c419", "aa95e08e", "0c41f33b", "61778c3d", "7648c269", "786993bb",
    "9cf6e3b6", "fec03151",
    # Deck 5.4 duplicates & merged micro-facts (11)
    "3fee42cd", "f1a8c19f", "07635192", "2324272d", "61e056c5", "e739e708",
    "10cc593e", "bf417bde", "c868866c", "da0221db", "ee5fab4b",
]


def run_migration(db_path: Path) -> None:
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")

    backup = make_backup(db_path)
    print(f"[BACKUP] Created pre-migration backup: {backup} ({backup.stat().st_size} bytes)")

    conn = sqlite3.connect(str(db_path), timeout=30)
    conn.execute("PRAGMA foreign_keys = ON;")
    cur = conn.cursor()

    try:
        # 1. Verify root deck exists
        root = cur.execute("SELECT id, name FROM decks WHERE id = ?", (ROOT_DECK_ID,)).fetchone()
        if not root:
            raise RuntimeError(f"Root deck {ROOT_DECK_ID} not found!")
        print(f"[ROOT] Found root deck: {root[1]} ({root[0]})")

        # 2. Create/update Archive top-level deck
        archive_deck_id = get_or_create_deck(cur, None, ARCHIVE_DECK_NAME, position=99, default_priority=10)

        # 3. Locate existing top-level children of SPAN 321 Exam 2 Tema 3
        top_children = {
            name: did
            for did, name in cur.execute(
                "SELECT id, name FROM decks WHERE parent_id = ?", (ROOT_DECK_ID,)
            ).fetchall()
        }
        d1_id = top_children["1 · Práctica Midterm 2 · Examen 2014 (verbatim)"]
        d2_id = top_children["2 · Priority 1 ★"]
        d3_id = top_children["3 · Práctica de ensayo (50%)"]
        d4_id = top_children["4 · Comparación: arte visigodo y musulmán (20%)"]
        d5_id = top_children["5 · Preguntas cortas (30%)"]

        # Normalize parent deck priorities & positions according to exam weights
        cur.execute("UPDATE decks SET position = 1, default_priority = 100 WHERE id = ?", (d1_id,))
        cur.execute("UPDATE decks SET position = 2, default_priority = 100 WHERE id = ?", (d2_id,))
        cur.execute("UPDATE decks SET position = 3, default_priority = 100 WHERE id = ?", (d3_id,))
        cur.execute("UPDATE decks SET position = 4, default_priority = 90 WHERE id = ?", (d4_id,))
        cur.execute("UPDATE decks SET position = 5, default_priority = 85 WHERE id = ?", (d5_id,))

        # 4. Create clean target subdecks under D3, D4, D5
        d3_1 = get_or_create_deck(cur, d3_id, "1 · Planes maestros de ensayo", position=1, default_priority=100)
        d3_2 = get_or_create_deck(cur, d3_id, "2 · Desarrollo por párrafos (bloques)", position=2, default_priority=95)
        d3_3 = get_or_create_deck(cur, d3_id, "3 · Expresión nivel 300: estructura y vocabulario", position=3, default_priority=95)

        d4_1 = get_or_create_deck(cur, d4_id, "1 · Comparaciones con imágenes", position=1, default_priority=95)
        d4_2 = get_or_create_deck(cur, d4_id, "2 · Ejes comparativos, vocabulario y método", position=2, default_priority=90)

        d5_1 = get_or_create_deck(cur, d5_id, "1 · Introducción y bárbaros", position=1, default_priority=85)
        d5_2 = get_or_create_deck(cur, d5_id, "2 · Visigodos: historia y sociedad", position=2, default_priority=85)
        d5_3 = get_or_create_deck(cur, d5_id, "3 · Árabes: invasión y fases", position=3, default_priority=85)
        d5_4 = get_or_create_deck(cur, d5_id, "4 · Civilización árabe, literatura y religión", position=4, default_priority=85)

        keep_deck_ids = {
            ROOT_DECK_ID, archive_deck_id,
            d1_id, d2_id, d3_id, d4_id, d5_id,
            d3_1, d3_2, d3_3,
            d4_1, d4_2,
            d5_1, d5_2, d5_3, d5_4,
        }

        # 5. Apply Deck 3 updates & inserts
        for pos, (pref, front, back, tags) in enumerate(DECK3_ESSAY_PLANS, 1):
            update_card_in_place(cur, pref, d3_1, front=front, back=back, priority=100, position=pos, tags=tags)
        for pos, (pref, front, back, tags) in enumerate(DECK3_REWRITE_BLOCKS, 1):
            update_card_in_place(cur, pref, d3_2, front=front, back=back, priority=95, position=pos, tags=tags)
        for offset, (front, back, tags) in enumerate(DECK3_NEW_BLOCKS, len(DECK3_REWRITE_BLOCKS) + 1):
            insert_new_card(cur, d3_2, front=front, back=back, priority=95, position=offset, tags=tags)
        for pos, (front, back, tags) in enumerate(DECK3_NEW_NIVEL300, 1):
            insert_new_card(cur, d3_3, front=front, back=back, priority=95, position=pos, tags=tags)

        # 6. Apply Deck 4 updates & inserts
        for pos, (pref, front, back, img, tags) in enumerate(DECK4_REWRITE_IMAGES, 1):
            update_card_in_place(cur, pref, d4_1, front=front, back=back, image=img, priority=95, position=pos, tags=tags)
        insert_new_card(
            cur, d4_1,
            front=DECK4_NEW_IMAGE[0],
            back=DECK4_NEW_IMAGE[1],
            image=DECK4_NEW_IMAGE[2],
            priority=100,
            position=len(DECK4_REWRITE_IMAGES) + 1,
            tags=DECK4_NEW_IMAGE[3],
        )
        for pos, (pref, front, back, tags) in enumerate(DECK4_MERGE_AXES, 1):
            update_card_in_place(cur, pref, d4_2, front=front, back=back, priority=90, position=pos, tags=tags)
        insert_new_card(
            cur, d4_2,
            front=DECK4_NEW_METHOD[0],
            back=DECK4_NEW_METHOD[1],
            priority=95,
            position=len(DECK4_MERGE_AXES) + 1,
            tags=DECK4_NEW_METHOD[2],
        )

        # 7. Apply Deck 5 updates
        for target_deck, group in [
            (d5_1, DECK5_1_INTRO),
            (d5_2, DECK5_2_VISIGODOS),
            (d5_3, DECK5_3_ARABES),
            (d5_4, DECK5_4_CIV),
        ]:
            for pos, (pref, front, back, tags, keep_text) in enumerate(group, 1):
                update_card_in_place(
                    cur, pref, target_deck,
                    front=front, back=back,
                    priority=85, position=pos,
                    tags=tags, keep_text=keep_text,
                )

        # 8. Move all 97 pruned/superseded cards to Archive deck (suspended=1, non-destructive)
        assert len(ARCHIVE_PREFIXES) == 97, f"Expected 97 archived cards, got {len(ARCHIVE_PREFIXES)}"
        for pos, pref in enumerate(ARCHIVE_PREFIXES, 1):
            cid = resolve_card_id(cur, pref)
            cur.execute(
                "UPDATE cards SET deck_id = ?, suspended = 1, priority = 10, position = ? WHERE id = ?",
                (archive_deck_id, pos, cid),
            )

        # 9. Clean up empty obsolete subdecks inside ROOT_DECK_ID subtree
        all_decks = cur.execute("SELECT id, parent_id, name FROM decks WHERE user_id = ?", (USER_ID,)).fetchall()
        children_map: dict[str | None, list[tuple[str, str]]] = {}
        for did, pid, name in all_decks:
            children_map.setdefault(pid, []).append((did, name))

        subtree_ids: list[str] = []
        def walk(did: str):
            for ch_id, _ in children_map.get(did, []):
                walk(ch_id)
                subtree_ids.append(ch_id)
        walk(ROOT_DECK_ID)

        removed_empty = []
        for did in subtree_ids:
            if did in keep_deck_ids:
                continue
            cnt = cur.execute("SELECT COUNT(*) FROM cards WHERE deck_id = ?", (did,)).fetchone()[0]
            child_cnt = cur.execute("SELECT COUNT(*) FROM decks WHERE parent_id = ?", (did,)).fetchone()[0]
            if cnt == 0 and child_cnt == 0:
                dname = cur.execute("SELECT name FROM decks WHERE id = ?", (did,)).fetchone()[0]
                cur.execute("DELETE FROM decks WHERE id = ?", (did,))
                removed_empty.append(dname)
            else:
                raise RuntimeError(f"Obsolete deck {did} still has {cnt} cards / {child_cnt} children!")

        conn.commit()
        print(f"[SUCCESS] Migration committed cleanly! Removed {len(removed_empty)} empty obsolete subdecks.")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def verify_migration(db_path: Path) -> None:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    cur = conn.cursor()

    print("\n================ POST-MIGRATION VERIFICATION ================")
    all_decks = cur.execute(
        "SELECT id, parent_id, name, position, default_priority FROM decks WHERE user_id = ?",
        (USER_ID,),
    ).fetchall()
    by_parent: dict[str | None, list[tuple]] = {}
    for d in all_decks:
        by_parent.setdefault(d[1], []).append(d)

    total_active = 0
    total_reviewed_active = 0

    def show_tree(did: str, indent: int = 0):
        nonlocal total_active, total_reviewed_active
        d = [x for x in all_decks if x[0] == did][0]
        cnt = cur.execute("SELECT COUNT(*) FROM cards WHERE deck_id = ? AND suspended = 0", (did,)).fetchone()[0]
        susp = cur.execute("SELECT COUNT(*) FROM cards WHERE deck_id = ? AND suspended = 1", (did,)).fetchone()[0]
        rev = cur.execute("SELECT COUNT(*) FROM cards WHERE deck_id = ? AND state != 'new'", (did,)).fetchone()[0]
        if did == ROOT_DECK_ID or indent > 0:
            total_active += cnt
            total_reviewed_active += rev
        extra = f" | {susp} suspended" if susp else ""
        print(f"{'  ' * indent}- {d[2]} ({cnt} active, {rev} reviewed{extra}) [prio={d[4]}]")
        for ch in sorted(by_parent.get(did, []), key=lambda x: (x[3], x[2])):
            show_tree(ch[0], indent + 1)

    show_tree(ROOT_DECK_ID)
    print(f"\nTOTAL ACTIVE CARDS under SPAN 321 Exam 2 Tema 3: {total_active} (reviewed: {total_reviewed_active})")

    arch_row = cur.execute(
        "SELECT id FROM decks WHERE user_id = ? AND name = ?", (USER_ID, ARCHIVE_DECK_NAME)
    ).fetchone()
    if arch_row:
        acnt = cur.execute("SELECT COUNT(*) FROM cards WHERE deck_id = ?", (arch_row[0],)).fetchone()[0]
        asusp = cur.execute("SELECT COUNT(*) FROM cards WHERE deck_id = ? AND suspended = 1", (arch_row[0],)).fetchone()[0]
        arev = cur.execute("SELECT COUNT(*) FROM cards WHERE deck_id = ? AND state != 'new'", (arch_row[0],)).fetchone()[0]
        print(f"ARCHIVE DECK '{ARCHIVE_DECK_NAME}': {acnt} cards ({asusp} suspended, {arev} reviewed)")

    # Verify all image references resolve on disk
    media_dir = db_path.parent / "media"
    img_rows = cur.execute(
        """
        SELECT c.id, n.field_values
        FROM cards c
        JOIN notes n ON n.id = c.note_id
        WHERE c.deck_id IN (
            WITH RECURSIVE sub(id) AS (
                SELECT id FROM decks WHERE id = ?
                UNION ALL
                SELECT d.id FROM decks d JOIN sub s ON d.parent_id = s.id
            )
            SELECT id FROM sub
        )
        """,
        (ROOT_DECK_ID,),
    ).fetchall()
    img_ok = 0
    img_missing = []
    for cid, fv_str in img_rows:
        fv = json.loads(fv_str)
        img = fv.get("Image")
        if img:
            fname = img.lstrip("/").replace("media/", "", 1)
            if (media_dir / fname).exists():
                img_ok += 1
            else:
                img_missing.append((cid[:8], img))
    print(f"IMAGE LINKS VERIFIED: {img_ok} OK, {len(img_missing)} missing {img_missing}")

    # Verify zero cards with empty Front/Back in active deck
    bad = []
    for cid, fv_str in img_rows:
        fv = json.loads(fv_str)
        if not (fv.get("Front") and fv.get("Back")):
            bad.append(cid[:8])
    print(f"CARD INTEGRITY (non-empty Front & Back): {len(img_rows) - len(bad)}/{len(img_rows)} OK (empty={bad})")
    conn.close()


if __name__ == "__main__":
    run_migration(LIVE_DB_PATH)
    verify_migration(LIVE_DB_PATH)
