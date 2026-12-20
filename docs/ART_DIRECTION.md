# Art direction

The channel looks like an editorial football magazine that moves: flat vector
illustration, strong compositions, restrained colour, and tactical diagrams that
explain rather than decorate. Everything here is original; nothing is traced,
copied or recoloured from another studio's work.

## 1. Illustration style

* Flat 2D vector look: solid fills, few gradients, no photographic texture.
* Confident silhouettes readable at phone size and at 1080p.
* Simplified anatomy: believable proportions, expressive posture, minimal facial
  detail at a distance.
* Editorial restraint: one clear subject, one supporting element, generous space.
* Shadows: one soft, low-opacity directional shadow at most. No drop-shadow soup.
* Texture: a faint grain or paper wash is allowed on backgrounds, never on faces.
* Diagrams are drawn, not screenshotted: arrows, zones, blocks and player markers
  are vector shapes with consistent stroke weights.

## 2. Palette

| Role | Hex | Use |
| --- | --- | --- |
| Deep navy | `#1F3446` | Backgrounds, night stadiums, primary text on cream |
| Warm yellow | `#E1A94B` | Emphasis, highlights, key arrows, accents |
| Cream | `#F6F3E9` | Paper background, panels, negative space |
| Muted teal | `#6FA9B8` | Secondary surfaces, pitch tones, calm contrast |
| Charcoal | `#2B2B2B` | Line work, typography, diagram strokes |
| White | `#FFFFFF` | Text on navy, player markers, breathing room |

Rules:

* One dominant background per scene (navy or cream), one accent (yellow), one
  supporting colour (teal).
* Club colours may appear when the story needs them, but desaturated and limited
  to two hues per scene.
* Never rely on colour alone to carry meaning; pair it with shape or label.

## 3. Characters

* Build a reference sheet before a character appears twice: face shape, hair,
  build, posture, clothing, distinguishing features.
* Store the description with the character and pass it into every prompt.
* Keep proportions consistent: roughly 7 heads tall for adults, consistent limb
  thickness and hand size.
* Real people are drawn as recognisable editorial likenesses, never as fake
  photographs, and never with a club badge or sponsor mark invented for them.
* Background characters are simplified silhouettes; they never carry a likeness.
* Emotional range comes from posture and framing first, facial detail second.

## 4. Composition

* One focal point per frame. If a viewer cannot name it in one second, recompose.
* Leave a calm area for on-screen text and for the camera move; the renderer pans
  and zooms, so edges must not hold critical information.
* Rule of thirds for subjects, centred symmetry for tactical diagrams.
* Depth through overlap and value, not through blur or 3D.
* Avoid edge clutter that a slow push-in would crop awkwardly.

## 5. Typography

* Headlines: a heavy grotesque, tight tracking, sentence case.
* Body and labels: a neutral sans, generous line height.
* On-screen text is short: a name, a number, a three-word claim. Long sentences
  belong in narration, not on the frame.
* Contrast: cream or white text on navy, charcoal text on cream. Never text over
  a busy illustration without a flat panel behind it.
* Minimum readable size at 1080p: 32 px; keep text out of the outer 5% safe area.

## 6. Backgrounds

* Stadium: simplified stands, floodlight glows, a horizon line, no advertising.
* Pitch: flat green or teal planes with clean line markings, mown stripes at low
  contrast.
* Interior: two or three flat planes suggesting a room; one prop that tells the
  story.
* Abstract: geometric fields from the palette when the story is conceptual.

## 7. Tactical diagrams

* Pitch drawn from above, consistent proportions, markings in charcoal at low
  opacity.
* Players: circles with a number, 18–22 px stroke at 1080p.
* Movement: solid arrows for runs, dashed for passes, curved for rotations.
* Zones: translucent blocks in teal or yellow at 20–30% opacity.
* One idea per diagram. If two ideas are needed, use two diagrams.
* Label with short words, placed outside the action.

## 8. Animation

* Camera: slow push-ins, gentle pans, occasional pull-outs. Nothing handheld.
* Entrances: 6–12 frame ease-out reveals for panels, labels and arrows.
* Diagrams: arrows draw on, players travel along paths, zones fade in.
* Emphasis: a soft yellow pulse or underline, used sparingly.
* Transitions: cuts inside a sequence, short cross-dissolves between chapters.
* Motion must explain: if an animation does not clarify the sentence being spoken,
  cut it.

## 9. Consistency rules

1. Same palette and stroke weights across an episode.
2. Same character reference for every appearance of that person.
3. Same pitch geometry for every tactical diagram in an episode.
4. Same type scale and safe areas for all on-screen text.
5. Every illustration passes inspection before it enters the timeline; the art
   direction is one of the scored criteria.

## 10. What we do not do

* No traced or recoloured artwork from other studios.
* No club crests, sponsor logos or broadcast graphics.
* No match photographs or broadcast frames.
* No likeness used to imply endorsement.
* No text baked into generated illustrations; text is added by the renderer so it
  stays sharp, editable and legible.

## The vector illustrator

`backend/app/vector_studio.py` is the default illustration source for a keyless run
and the reference for what "on brand" means. It draws each scene at 2× and downsamples,
so edges stay clean at 1920 × 1080:

| Scene | What is drawn |
|---|---|
| `touchline` | A manager in a long coat seen from behind, stand, floodlights and a pitch running away to the goal |
| `crowd` | Tiered stand as texture, a draped banner over the front rail and two flags |
| `stadium` | Roof line, stand, floodlights and a wide pitch sweeping to the left of frame |
| `board` | Cream whiteboard, true 105×68 markings, two teams of magnets, chalk pocket, arrows, label chips |
| `pitch` | Full pitch from above, half-space bands, numbered 4-3-3 against 4-4-2, curved runs |
| `press` | Sponsor wall, manager from behind at a table, two microphones |
| `trophy` | Plinth, cup with handles, confetti, two blurred figures |

Rules the illustrator follows: the palette never leaves the six brand colours, shadows
are one flat tone, figures are built from the same body kit (hair-covered head, neck,
sloping shoulders, torso, shorts, socks, boots) at consistent proportions, and no text
is baked into the artwork — labels are drawn as chips only where a diagram needs them,
and the rest of the typography belongs to Remotion.

People are drawn from behind or at a distance, never face on. A flat vector face is the
one thing this idiom cannot fake: at close range a featureless oval reads as a mannequin,
so the camera stays behind the shoulder and the storytelling is carried by posture,
framing, depth and the diagram. Character consistency then follows from the body kit
(proportions, coat, scarf, hair tone) rather than from a rendered likeness.

## Illustration providers

The image model decides whether the house style survives contact with the brief.
These were compared on the same two scenes (a character shot and a tactical
diagram), drawn through Cloudflare Workers AI on the free Neuron allowance.

| Model | Frame | Verdict |
|---|---|---|
| `@cf/black-forest-labs/flux-1-schnell` | 1024x1024 only | Rejected as a default. Four steps of distillation leaves flat, washed colour, and a square frame is cropped to 16:9, losing the top and bottom of every composition. |
| `@cf/black-forest-labs/flux-2-klein-9b` | 1280x720 | **Default.** Composed widescreen frames, confident character drawing, holds the navy/amber/cream palette. |
| `@cf/black-forest-labs/flux-2-dev` | 1280x720 | Best tactical diagrams: navy grid overlay, clean pitch markings, readable movement arrows. Use it for scenes that are mostly diagram. |
| `@cf/leonardo/phoenix-1.0` | 1280x720 | Cleanest flat vector of the set, but breaks down on diagram detail. A good alternative when a story wants a sparser look. |
| `@cf/leonardo/lucid-origin` | 1280x720 | Painterly and photographic. Does not match this style guide. |
| studio vector engine | 2048x1152 | Free and unlimited, exact palette, no text artefacts. Draws stadium, pitch and diagram motifs well; cannot depict an arbitrary office scene or a specific person. Use it for diagrams and for work that must not spend Neurons. |

Two rules follow from this:

1. A model that cannot draw widescreen is not usable for a 16:9 channel, however
   good its square output looks.
2. A brief must never name a brand mark. Asking for "a tablet showing the
   Clearlake Capital logo" gets a crest drawn with a misspelt name under it, and
   the studio cannot license the mark anyway. Briefs are rewritten to the plain
   object that carries it, and an inspector that sees a crest rejects the image
   as a critical defect regardless of its score.

## Ink plate (alternative art direction)

Set `ART_STYLE=ink` to print the episodes as an engraved two-colour plate instead of
the flat vector house style. It is the same pipeline; the style reaches both halves of
the look, so they cannot drift apart.

What changes:

- **The illustrator's brief** swaps the flat-vector clause for linework: black ink,
  cross-hatching for shadow, stippling for distance, uncovered paper for highlights,
  one red accent (`#AC2420`) on a single element, on warm paper `#ECE8DD`.
- **The vector illustrator** prints through `_ink_print`, reducing its drawing to
  three tones on paper and taking the accent from whatever the scene used as its
  emphasis colour.
- **The renderer** swaps the tokens in `remotion/src/style.ts`: paper background, serif
  type, red rule, paper grain and a print-style edge falloff instead of the navy scrim.

The free illustrator path reaches the two-colour plate but not the line quality: a tone
reduction of flat shapes gives grey shapes with an accent, not hatching. Linework at the
reference standard needs an illustrator that draws lines, which is the image model's job,
not the renderer's.
