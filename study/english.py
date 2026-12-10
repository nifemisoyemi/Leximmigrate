"""English test practice: reading, writing and speaking.

How the real test works (unchanged by the 2025 civics test):
  - Reading: the officer shows a sentence (on a tablet) and you read it out
    loud. You get up to 3 sentences and need to read 1 correctly.
  - Writing: the officer reads a sentence out loud and you write it (on a
    tablet, with a stylus). Up to 3 sentences, 1 correct to pass.
  - Speaking: there is no separate test. The officer judges your English
    while going over your application with you.

The real test sentences are not public, but every word comes from the
official USCIS reading and writing vocabulary lists. Each practice sentence
below uses only words from those lists (checked by study/tests.py), in the
same style: you READ a question, then WRITE its answer.
"""

READING_WORDS = {
    # people
    "abraham", "lincoln", "george", "washington",
    # civics
    "american", "flag", "bill", "of", "rights", "capital", "citizen", "city", "congress",
    "country", "father", "our", "government", "president", "right", "senators",
    "state", "states", "white", "house",
    # places
    "america", "u.s.", "united",
    # holidays
    "presidents'", "day", "memorial", "independence", "labor", "columbus", "thanksgiving",
    # question words
    "how", "what", "when", "where", "who", "why",
    # verbs
    "can", "come", "do", "does", "elects", "have", "has", "is", "are", "was", "be",
    "lives", "lived", "meet", "name", "pay", "vote", "want",
    # other (function)
    "a", "for", "here", "in", "on", "the", "to", "we",
    # other (content)
    "colors", "dollar", "first", "largest", "many", "most", "north", "one", "people",
    "second", "south",
}

WRITING_WORDS = {
    # people
    "adams", "lincoln", "washington",
    # civics
    "american", "indians", "capital", "citizens", "civil", "war", "congress", "father",
    "of", "our", "country", "flag", "free", "freedom", "speech", "president", "right",
    "senators", "state", "states", "white", "house",
    # places
    "alaska", "california", "canada", "delaware", "mexico", "new", "york", "city",
    "united", "d.c.",
    # months
    "february", "may", "june", "july", "september", "october", "november",
    # holidays
    "presidents'", "day", "memorial", "flag", "independence", "labor", "columbus",
    "thanksgiving",
    # verbs
    "can", "come", "elect", "have", "has", "is", "was", "be", "lives", "lived", "meets",
    "pay", "vote", "want",
    # other (function)
    "and", "during", "for", "here", "in", "on", "the", "to", "we",
    # other (content)
    "blue", "dollar", "bill", "fifty", "50", "first", "largest", "most", "north", "one",
    "hundred", "100", "people", "red", "second", "south", "taxes", "white",
}

# (read this question, then write this answer)
PAIRS = [
    ("Who was the first President?", "Washington was the first President."),
    ("What is the capital of the United States?", "Washington, D.C. is the capital of the United States."),
    ("Who is the Father of Our Country?", "Washington is the Father of Our Country."),
    ("Who was the second President?", "Adams was the second President."),
    ("Who was Abraham Lincoln?", "Lincoln was President during the Civil War."),
    ("What is the largest state?", "Alaska is the largest state."),
    ("What state has the most people?", "California has the most people."),
    ("What country is north of the United States?", "Canada is north of the United States."),
    ("What country is south of the United States?", "Mexico is south of the United States."),
    ("Where is the White House?", "The White House is in Washington, D.C."),
    ("Who lives in the White House?", "The President lives in the White House."),
    ("What are the colors of the American flag?", "The flag is red, white, and blue."),
    ("Who is on the dollar bill?", "Washington is on the dollar bill."),
    ("Why do people come to America?", "People come here to be free."),
    ("What is one right in the Bill of Rights?", "We have freedom of speech."),
    ("Who can vote?", "Citizens can vote."),
    ("Who elects Congress?", "The people elect Congress."),
    ("When does Congress meet?", "Congress meets in Washington, D.C."),
    ("How many Senators do we have?", "The United States has one hundred Senators."),
    ("When is Presidents' Day?", "Presidents' Day is in February."),
    ("When is Memorial Day?", "Memorial Day is in May."),
    ("When is Flag Day?", "Flag Day is in June."),
    ("When is Independence Day?", "Independence Day is in July."),
    ("When is Labor Day?", "Labor Day is in September."),
    ("When is Columbus Day?", "Columbus Day is in October."),
    ("When is Thanksgiving?", "Thanksgiving is in November."),
    ("What do we pay to the government?", "We pay taxes."),
]

# Things an officer commonly says or asks at the interview, with what it means.
# General phrases only: nothing about how to answer a legal question.
SPEAKING = [
    ("Please stand and raise your right hand.", "The officer is about to ask you to promise to tell the truth. Stand up and lift your right hand."),
    ("Do you promise to tell the truth and nothing but the truth?", "Say \"Yes, I do.\" You are promising that everything you say today is true."),
    ("Please have a seat.", "You can sit down now."),
    ("May I see your green card, passport and ID?", "Hand the officer the documents from your appointment notice."),
    ("What is your full name?", "Say your complete legal name, as it is on your application."),
    ("What is your date of birth?", "Say the day, month and year you were born."),
    ("What is your current address?", "Say where you live now: street, city, state and ZIP code."),
    ("Are you married? What is your spouse's name?", "The officer is asking if you have a husband or wife, and their name."),
    ("How many children do you have?", "Say the number of sons and daughters you have, of any age."),
    ("Where do you work? What do you do?", "Say your employer and your job. If you don't work, you can say so."),
    ("Have you traveled outside the United States since you became a permanent resident?", "The officer is asking about trips to other countries since you got your green card."),
    ("Why do you want to become a U.S. citizen?", "There is no wrong answer. Say it in your own simple words."),
    ("What does \"oath\" mean?", "An oath is a promise. Officers sometimes ask what words like this mean."),
    ("Do you understand the question? Can you explain it in your own words?", "If you don't understand, it's okay to say \"Can you repeat that, please?\""),
    ("Do you have any questions for me?", "You can ask what happens next, or say \"No, thank you.\""),
]


def words(sentence):
    """The words of a sentence, as they appear on the vocabulary lists."""
    out = []
    for raw in sentence.replace(",", " ").replace("?", " ").split():
        w = raw.lower()
        if w.endswith(".") and w not in ("d.c.", "u.s."):
            w = w[:-1]
        if w:
            out.append(w)
    return out
