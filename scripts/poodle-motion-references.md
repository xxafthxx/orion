# Poodle Warrior movement references

Reference research for the procedural animation in `ui/js/poodle.js`:

- [Dogs Australia: Poodle](https://dogsaustralia.org.au/BrowseBreed/browse-a-breed/198/Poodle%20(Standard)):
  light movement with a steady topline. This informs the reduced body bounce and upright carriage.
- [Poodle Club of America: breed standard](https://poodleclubofamerica.org/akc-breed-standard/):
  the show gait is a springy trot. The HUD's slower walk deliberately uses four separate footfalls,
  rather than copying diagonal trotting pairs at walking speed.
- [Sage at Westminster, official show footage](https://www.youtube.com/watch?v=OV2eNESijC8):
  real miniature poodle locomotion reference, including movement around the ring.
- [Toby, toy poodle training videos](https://www.westerwaldkennel.com/gallery/training-videos/toby/):
  lists sit, stand and down position changes. The video page was found in search but timed out when
  opened in this session; it was not used for frame-by-frame measurements.

The rig is procedural, not motion capture. Design choices: brake before lowering the pelvis, fold the
hind legs with the knees forward, keep the forepaws supporting the chest, counter-rotate the head,
and rise before walking away. Turning uses successive world-space foot placements with predicted
landing positions; the head leads the body slightly. Inverse kinematics keeps paws near their support
targets. Soft reach limiting prevents snaps near full leg extension; it can cause a small temporary
contact error during transitions. Settled sitting contacts are exact.

2026-11-17 stance correction: rechecked the PCA standard above, especially Forequarters and Hindquarters.
The front elbow belongs high beneath the shoulder, with a long, nearly upright forearm. The rear leg
has a forward-bending stifle, a backward-sloping shin, and a separate short vertical hock-to-heel segment;
it is not the same two-segment shape as a foreleg. Rear paw targets sit near the back of the rump.
The rig now uses these distinct proportions, keeps paws level, and finishes stops with small steps to
parallel support positions. Turns and swing trajectories are slower to avoid whipping bent joints.
These are stylized anatomical proportions, not measurements from an individual dog.

Validation: `node scripts/test_poodle.mjs` exercises the actual Three.js scene at 30/60/120 fps,
including ground support, sitting contact stability, edge turns, hop and hope recovery. It also checks
high elbows, upright rear hocks, level paws and parallel settled stance. Rotation continuity is measured
as quaternion angular distance rather than Euler components; the original 0.4-radian limit is retained.
The slower turns have longer settling windows. A temporary solid-mesh render of the same rig was used
to inspect standing side/front and sitting side silhouettes independently of bloom.

2026-11-17 gait and rear-leg revision (Claude Code): the owner found the four-beat walk read as legs moving
"one by one" and wanted the back legs stretched further back. The rig now uses the easy trot the PCA standard
describes as the poodle's moving gait: diagonal pairs (front-left with hind-right, front-right with hind-left)
share a phase, duty factor 0.58, longer and fewer strides, and the body rises over each pair's mid-stance.
Stop repositioning steps also go in diagonal pairs. Rear paws now stand at x = -0.36 (behind the rump, as in a
stacked show stance) with a longer thigh/shin (0.23/0.22) and the short upright hock kept. The test asserts
diagonal partners share ground contact and the stance targets. Inspected with a headless solid-mesh render.

2026-11-17 show-stance rebuild and behaviours (Claude Code): the owner supplied a side photo of a white standard
poodle in a continental clip standing stacked, and asked for that stance, better animation, walking into the
foreground and background, a bigger dog, sitting and lying down on her own, and an occasional chase of the mouse.
Proportions were measured from the photo (height to topknot = 1): withers about 0.63, mane from the chest front
(x +0.38) back to about x -0.12 and down to y 0.35, clipped loin and rump with hip rosettes, tail pom-pom carried
high at about y 0.8, forelegs upright under the shoulders with a bracelet pom-pom from the floor to y 0.21, hind
paws stretched back to x -0.42 with vertical hocks and bracelets. World size 0.44 -> 0.78.
Motion: she wanders over a fixed floor plane (z from -1.2 behind the core to about +1.15 toward the viewer), big
turns swing round through facing the viewer, and turn rate is capped so the feet keep up. Trotting, paws land
closer under the body than in the show stance; the stance returns when she stops. Lifts count from touchdown, so
a late landing after speeding up never drags a paw. Catch-up steps go in diagonal pairs. Sitting and lying fold the
rear hocks flat on the floor; lying levels the body low and slides the forepaws forward (sphinx); a dozing dog lowers
its head and closes its eyes. A play bow precedes a chase. Hovering the pointer over her starts a chase with a 35%
chance, then rests 25-45 s (6 s after a miss); she runs to the pointer's floor point and pounces when close.
Validation: `node scripts/test_poodle.mjs` (also run by selftest) and headless solid-mesh and plexus renders.

2026-11-17 gait rework from the owner's reference video (Claude Code):
[Dog Gaits](https://www.youtube.com/watch?v=WrR3fVQ3W3s), a 29 s animated breakdown with footfall diagrams
(walk 0-4 s, amble 5-9 s, pace 11-14 s, trot 15-19 s, canter 20-24 s, gallop 25-29 s). Frames were stepped
through in a browser. Observations used: the walk is four-beat, lateral sequence (left hind, left fore, right
hind, right fore), mostly three paws down, cycle about 1.2 s; the trot moves diagonal pairs; the gallop is rotary
(left hind, right hind, right fore, left fore) with two flights, an extended one (forelegs reaching, hind legs
trailing) and a gathered one (all legs under an arched back), cycle about 0.4 s, legs sweeping roughly
1.2-1.5 rad between frames 0.05 s apart.
Implementation: a gait table (touchdown phase per leg, duty factor, stride, swing height) blended by speed:
walk 0.36, trot 0.75 (about 30% of trips), gallop 1.6 world units/s for chases and zoomies. The back flexes
at a waist joint (hind legs, loin, rump and tail hang from it). Gallop swings trail the hind paw back after
push-off and reach the forepaw forward before landing. Swings re-aim their landing every tick and end on the
paw's next touchdown beat, so paws rejoin the footfall order after speed changes.
Validation: `node scripts/test_poodle.mjs` checks the walk and gallop footfall order, trot pairing, gallop
flight phases and back flex, plus smoothness (0.4 rad per frame; running frames 30 rad/s). Silhouette strips
of all three gaits were rendered side-on and compared with the reference frames.

2026-11-17 real standard poodle footage (Claude Code): two Shutterstock preview clips the owner supplied,
[1092652725](https://www.shutterstock.com/video/clip-1092652725-4k-standard-poodle-on-green-screen-isolated)
(walks across, stops, runs off and back) and
[1092882377](https://www.shutterstock.com/video/clip-1092882377-4k-standard-poodle-on-green-screen-isolated)
(walks in, turns to the camera, sits). Frames were keyed off the green screen in the browser and viewed as
silhouettes; nothing was downloaded or saved. Observations used: the walk swings the legs in a wide inverted V,
the forefoot lifts with the wrist folded back and then reaches forward before landing, the neck is carried
forward while moving, and the trot (clip 1, 4.0-4.9 s) covers about 1.1 body heights per second at about 1.9
strides per second with long reaching strides, a level back and the head forward and lower.
Changes: walk 0.46 (was 0.36) and trot 0.92 (was 0.75) world units/s, walk stride 0.52, higher forefoot lift,
swing shaping (forefoot early and reaching, hind foot trailing) at every gait, neck reach scaled by gait.
The test's smoothness limits became rates: 14 rad/s walking and standing, 30 rad/s trotting and galloping.
Fixes found along the way: sniffing no longer tips the body in one frame; hope's raised paws stay just below the
shoulder (above it the upper arm's rotation was unstable); landing headings use the turn rate, not the steering
error's sign, which could flip mid-turn and jerk a swinging paw sideways.

2026-11-17 legs and turning (Claude Code): the owner found the legs looked broken into pieces, the forelegs set
too far back, and the turns unlike a real dog's, and sent a hand-drawn dog turnaround sheet: the head drops and
leads, the body curls into a C, the forequarters swing round through facing the viewer while the hind feet stay
nearly put, then the dog walks off. Changes: every leg segment is a tapered run of fur overlapping the next, with
a round of fur at each joint (haunch, stifle, point of hock, elbow); forelegs moved forward to x 0.22-0.25 under the
neck with a forechest puff ahead of them and the mane swept back behind; wandering turns are walking arcs (big
heading changes slow her to 35%, never to a stop); slow turns pivot about a point between the hind feet; a turn
lead swings the neck and head first, dips the head on big turns, and bends the hindquarters toward the inside
of the turn. She squares her feet before sitting; the sit pitch is 0.7 with the haunches 0.35 lower.
Validation: `node scripts/test_poodle.mjs` adds a turnaround check (front paws travel more than hind paws while
turning on the spot; neck lead and body bend present) and a dedicated trot run.

2026-11-22 turning, C-bend and crossover (Claude Code): the owner saw her shuffle many small steps when turning,
wanted a clearer C-shaped body, and noted that dogs cross the outside foreleg over in tight turns.
How dogs turn (general canine locomotion and agility-handling descriptions; no new footage was measured):
- A dog turning on the spot pivots on its hind legs: the hind feet make small repositioning steps while the
  forequarters swing round, and the head and neck lead into the turn.
- The forelegs move the front end sideways either by side-stepping or, more economically in tight turns, by a
  crossover: the outside foreleg crosses in front of the inside one and lands on its inside, then the inside foreleg
  steps out from behind. Walking turns are arcs of normal strides, not faster steps.
- The spine bends laterally through its length (the C): head and neck toward the inside, the rump also comes round
  toward the inside while the ribcage bulges outward.
Implementation: standing, steps are need-driven (a paw steps when the body has left it behind and lands at the
heading the turn is heading for), the pivot is on the hind feet, the inside foreleg opens the turn and the outside
one crosses over on tight pivots; forequarters and hindquarters hang from a waist joint and curl toward the inside.
Sitting is a tuck sit (hind paws step in first), lying walks the forepaws out, the play bow bounces them forward,
so planted paws no longer slide. Validation numbers are in CHANGES.md (2026-11-22). Renders were point-sampled
silhouettes of the real scene graph (top view of a pivot coloured by part, side views of the poses).

2026-11-22 animation redo (Claude Code): the owner's photos of stacked continental-clip standard poodles (side and
three-quarter) set the stance: forelegs vertical under the front of the chest, hind paws well behind the rump with
vertical hocks and a sloping shin. From general canine gait anatomy: in swing the carpus (wrist) flexes strongly
and extends just before touchdown, the tarsus (hock) flexes then extends, and the heel lifts at push-off; the
scapula slides with the foreleg. The rig now models these (see CHANGES.md for numbers).

2026-11-22 foreleg rebuild (Claude Code): the dog's forelimb has no bony joint to the trunk (the thorax hangs in a
muscle sling between the shoulder blades), and from the side the visible leg is the forearm from the elbow at the
bottom of the chest down to the carpus. The rig now places the elbow there instead of solving a shoulder-elbow IK,
so the forearm never kinks; the carpus folds in the swing. The rear metatarsus rolls over the paw through stance.
