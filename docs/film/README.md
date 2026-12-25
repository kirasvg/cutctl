# The film on the project page

24 seconds of the Artemis I night launch, cut with cutctl. The cuts follow the words of the
launch commentary. The only sound is the recording itself.

**Source.** NASA, "Artemis I Isolated Launch Views", 16 November 2022,
[KSC-20221116-MH-AJN01-0001](https://images.nasa.gov/details/KSC-20221116-MH-AJN01-0001-Artemis_I_Isolated_Launch_Views-3314595).
NASA imagery is generally not subject to copyright in the United States; see
[NASA's media guidelines](https://www.nasa.gov/nasa-brand-center/images-and-media/).
NASA does not endorse cutctl.

**Picture.** Nine pieces of that recording, named by where they start in it (seconds): pad 1080,
arm 849, core 871, mlp 1034, tower 1064, liftoff 1090, steam 1014, rocketcam 1188, embers 1124.
Graded and cropped; numbers and one title added.

**Sound.** The commentary and engines from 62 seconds into the recording. Filtered, levelled, and
given some overtones of the low roar so a phone speaker can play it. Nothing was synthesised from
scratch and no other sound was added.

**The four requests.** Each file in `edits/` is what Qwen3.5 4B made of `edits/launch.edit.json`
with `cutctl assist EDIT "request"`, offline on an M3 Mac with 8 GB of memory. One run each,
unedited. While preparing the page we found and fixed two faults in the steps themselves
(a sized title that shrank when asked to grow, and no step for changing the frame's shape);
the results shown are from after those fixes.

**Critic.** `first.edit.json` is the render that failed the flashing check. The pace limit was
set to 3.4 s and the beat check turned off, because the film follows a voice and not a tempo.

`make_film.py` writes the edit. The footage is not stored here; download it from NASA.

**Opening of the page.** 72 stills from the wide shot (`night/`), one eighth of a second apart.
The recording's camera number, 907, is painted out of them; it stays visible in the film.

The `readme-*` pictures in the project README are made from the same renders and numbers.
