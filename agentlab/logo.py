"""The octopus, drawn by hand after docs/agentlab-octopus-16.png (16 x 16): flat colours and hard edges. Each
character cell holds one pixel above another, written as four dots, 16 cells by 8. A letter is a colour in COLOURS
and "." is nothing."""

COLOURS = {
    "n": "#10163e",
    "o": "#f45a14",
    "t": "#22c8c4",
    "c": "#fcf0d6",
    "r": "#e81e28",
}

SMALL = (
    "..........nnnnnnnn..............",
    "........oooooooooooo............",
    "......ooccoooooooooooo..........",
    "......oooooooooooooooo..........",
    "....tttttttttttttttttttt....tt..",
    "....ttnnnnnnttttnnnnnntt..cccccc",
    "....ttccnnccttttccnncctt..ccttcc",
    "....tttttttttttttttttttt..cccccc",
    "......oooooooooooooooo....oooo..",
    "..oooo..ccccttttcccc....oooo....",
    "oooo..ooccccttttccccoooooooo....",
    "rrrr..ooccccccttttccccoo........",
    "ccccccooccccccccccccccoo..oooo..",
    "..oooo..nnccccnnnnccnn....oooo..",
    "....oooottttttttttttttoooooooo..",
    "......tttttttttttttttttt........",
)
