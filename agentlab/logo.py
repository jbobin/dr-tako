"""The head of the octopus in docs/agentlab-octopus.png as dots, four to a character cell, converted once. A letter is a
colour in COLOURS and "." is nothing. A cell shows two colours at most, and the dots are chosen so."""

COLOURS = {
    "n": "#10163e",
    "o": "#f45a14",
    "t": "#22c8c4",
    "c": "#fcf0d6",
    "r": "#e81e28",
    "b": "#963e1e",
}

SMALL = (
    "............onnnnnno............",
    ".......nnnnnoooooooonnnnn.......",
    "....nnooooooooooooooooooonn.....",
    "..nnoocccooooooooooooooooonnn...",
    ".nooocooooooooooooooooooooooonn.",
    "nnocoooooooooooooooooooooooooon.",
    "oooooooooonnnnnnttnttttttttnnnon",
    "ooonnnttttttttttttttttttttttttnn",
    "oontccttttttttttttttttttttttttnn",
    "nnntcnnntnnnnntntttntnnnccccttnn",
    "tnntttncccccccnttttncccccctnttnn",
    "nnnnttcnncccnctnoonnttoonntttnn.",
    ".noonnttttttnnooooooontttttnnn.n",
    "nnnnoooooooooooooooooooooonnn...",
    "oonnnnnnoooooooooooooooonnnn....",
    "oo.n........ooooooo.....cc...n..",
)
