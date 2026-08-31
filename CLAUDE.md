# PhotoManip

Java Swing desktop app for tagging and organizing photos on a magnetic
"light table," with drag-based grouping and simple photo-to-photo
animation. CS 4470 final project.

## Build & run
No build tool — plain `javac`/`java`. All classes live in `source/` with
no package declaration.

- Compile: `cd source && javac *.java`
- Run: `cd source && java hw5` (entry point is `hw5.main`)
- `album.jar` at the repo root is a prebuilt jar; rebuild it after source
  changes if it needs to stay in sync (`cd source && jar cfe ../album.jar hw5 *.class`).

## No test suite
There are no automated tests. Verify changes by compiling cleanly and,
when the change affects UI behavior, running the app and exercising the
flow in README.txt (Import a photo -> tag it -> Grid View -> Magnet
Mode -> drag).

## Known limitation
Multiple photos in one animation don't get their tags set correctly (see
README.txt) — don't assume that path works when testing.
