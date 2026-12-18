"""Lines from old books and plays that a scene may quote, word for word, with the credit for the description.

Only works in the public domain in the United States and the European Union: published before 1931 by authors who
died before 1956 (the channel is heard from Europe, where the author's life plus 70 years counts). Translations are
left out (a translation has its own copyright), and so are film lines: the old pictures this channel sounds like are
still under copyright. The scene writer never retypes a quote; it picks one by id and the text comes from here.
"""

QUOTES = [
    # id, lines (a second line is a second speaker), author, work, year, mood
    ("gatsby-current", ["So we beat on, boats against the current, borne back ceaselessly into the past."],
     "F. Scott Fitzgerald", "The Great Gatsby", 1925, "regret, the end of something"),
    ("gatsby-within", ["I was within and without, simultaneously enchanted and repelled by the inexhaustible "
                       "variety of life."], "F. Scott Fitzgerald", "The Great Gatsby", 1925, "a city night, watching"),
    ("gatsby-pursued", ["There are only the pursued, the pursuing, the busy and the tired."],
     "F. Scott Fitzgerald", "The Great Gatsby", 1925, "cynical, late"),
    ("gatsby-repeat", ["Can't repeat the past? Why of course you can!"],
     "F. Scott Fitzgerald", "The Great Gatsby", 1925, "a man who will not let go"),
    ("gatsby-fall", ["Life starts all over again when it gets crisp in the fall."],
     "F. Scott Fitzgerald", "The Great Gatsby", 1925, "hope, autumn"),
    ("paradise-know", ["I know myself, but that is all."],
     "F. Scott Fitzgerald", "This Side of Paradise", 1920, "alone, honest"),
    ("windermere-gutter", ["We are all in the gutter, but some of us are looking at the stars."],
     "Oscar Wilde", "Lady Windermere's Fan", 1892, "night street, longing"),
    ("windermere-temptation", ["I can resist everything except temptation."],
     "Oscar Wilde", "Lady Windermere's Fan", 1892, "witty, a bar"),
    ("windermere-experience", ["Experience is the name every one gives to their mistakes."],
     "Oscar Wilde", "Lady Windermere's Fan", 1892, "wry, older and wiser"),
    ("windermere-serious", ["Life is far too important a thing ever to talk seriously about it."],
     "Oscar Wilde", "Lady Windermere's Fan", 1892, "witty, a party"),
    ("dorian-yield", ["The only way to get rid of a temptation is to yield to it."],
     "Oscar Wilde", "The Picture of Dorian Gray", 1890, "seduction"),
    ("dorian-talked", ["There is only one thing in the world worse than being talked about, and that is not being "
                       "talked about."], "Oscar Wilde", "The Picture of Dorian Gray", 1890, "fame, gossip"),
    ("dorian-price", ["Nowadays people know the price of everything and the value of nothing."],
     "Oscar Wilde", "The Picture of Dorian Gray", 1890, "money, business"),
    ("earnest-truth", ["The truth is rarely pure and never simple."],
     "Oscar Wilde", "The Importance of Being Earnest", 1895, "a secret, a lie"),
    ("earnest-mothers", ["All women become like their mothers. That is their tragedy.", "No man does. That's his."],
     "Oscar Wilde", "The Importance of Being Earnest", 1895, "two people sparring"),
    ("ideal-romance", ["To love oneself is the beginning of a lifelong romance."],
     "Oscar Wilde", "An Ideal Husband", 1895, "vanity, a mirror"),
    ("woman-garden", ["The Book of Life begins with a man and a woman in a garden.", "It ends with Revelations."],
     "Oscar Wilde", "A Woman of No Importance", 1893, "a man and a woman, a sharp reply"),
    ("tempest-dreams", ["We are such stuff as dreams are made on, and our little life is rounded with a sleep."],
     "William Shakespeare", "The Tempest", 1611, "the end of the night"),
    ("macbeth-shadow", ["Life's but a walking shadow, a poor player that struts and frets his hour upon the stage, "
                        "and then is heard no more."], "William Shakespeare", "Macbeth", 1606, "despair, power"),
    ("hamlet-thinking", ["There is nothing either good or bad, but thinking makes it so."],
     "William Shakespeare", "Hamlet", 1603, "a choice, doubt"),
    ("caesar-stars", ["The fault, dear Brutus, is not in our stars, but in ourselves."],
     "William Shakespeare", "Julius Caesar", 1599, "blame, ambition"),
    ("walden-desperation", ["The mass of men lead lives of quiet desperation."],
     "Henry David Thoreau", "Walden", 1854, "the office, the city"),
    ("poe-dream", ["All that we see or seem is but a dream within a dream."],
     "Edgar Allan Poe", "A Dream Within a Dream", 1849, "fog, unreal"),
    ("poe-day", ["Those who dream by day are cognizant of many things which escape those who dream only by night."],
     "Edgar Allan Poe", "Eleonora", 1842, "a dreamer"),
    ("conrad-alone", ["We live, as we dream, alone."],
     "Joseph Conrad", "Heart of Darkness", 1899, "alone, the sea, the dark"),
    ("dickens-better", ["It is a far, far better thing that I do, than I have ever done; it is a far, far better "
                        "rest that I go to than I have ever known."], "Charles Dickens", "A Tale of Two Cities", 1859,
     "sacrifice, farewell"),
    ("dickens-times", ["It was the best of times, it was the worst of times."],
     "Charles Dickens", "A Tale of Two Cities", 1859, "looking back"),
]

BY_ID = {row[0]: {"id": row[0], "lines": row[1], "author": row[2], "work": row[3], "year": row[4], "mood": row[5]}
         for row in QUOTES}


def get(ident):
    return BY_ID[ident]


def credit(ident):
    quote = BY_ID[ident]
    return f"{quote['author']}, {quote['work']} ({quote['year']})"


def choices(used=()):
    """Quotes for the writer to choose from, the ones not heard lately first."""
    fresh = [row for key, row in BY_ID.items() if key not in set(used)]
    return fresh or list(BY_ID.values())
