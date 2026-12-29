"""Studio drum tiles and compatibility tones for earlier firmware."""

DRUMS = (
    (36, "底鼓", "KICK", "#70baff"),
    (38, "军鼓", "SNARE", "#70e5d0"),
    (42, "闭合踩镲", "CLOSED HAT", "#f1c471"),
    (46, "开放踩镲", "OPEN HAT", "#efad71"),
    (45, "低音通鼓", "LOW TOM", "#b7a9ff"),
    (49, "碎音镲", "CRASH", "#f897ab"),
)

BY_NOTE = {drum[0]: drum for drum in DRUMS}
BY_NOTE.update({
    47: (47, "嗵鼓2", "LOW-MID TOM", "#b7a9ff"),
    50: (50, "嗵鼓1", "HIGH TOM", "#b7a9ff"),
    51: (51, "叮叮镲", "RIDE CYMBAL", "#f897ab"),
})

# Older firmware emitted these three voices, which share the existing tiles.
VISIBLE_PAD = {47: 45, 50: 45, 51: 49}
