+++
title = "The Role of AI in Building the Tracker"
published = 2026-12-22
category = "analysis"
summary = "Where AI was and wasn't used in the algorithm, website, and analysis."
+++

The use of AI is extremely prevalent in the tech world right now. While I don't think its usage is itself an anti-signal, I do think it can do a phenomenal job of increasing the speed and presentation quality of undercooked ideas. In the interest of transparency and intellectual honesty, I wanted to put something on the record explicitly detailing where AI was and wasn't used in this project. Each section lists a different area of the Tracker and, if AI was used, how.

## Running the algorithm

The "algorithm" is the code on my home computer that scans the Legislature's website, processes the data, and sends reports to the site. It uses **no AI at all**. I kept AI out of the decision making on purpose: it doesn't always give the same answer to the same input, and it can hallucinate. Either one would hurt the quality of the results.

Early on in the project's development, I ran an AI on my computer that read downloaded documents and guessed whether each one was a summary or a vote. It sped up (but didn't replace) human review, and I audited 100% of its output. Once [committees made documentation easier to find](/updates/committee-votes-moved-to-web-pages) and my algorithms got better at spotting the patterns, I stopped needing it. It hasn't been used in about a year. This practice was [publicly disclosed in the methodology](https://github.com/arbowl/beacon-hill-compliance-tracker/blob/main/METHODOLOGY.md).

## Developing the algorithm

I use AI to help _write_ the code for the algorithm, but sparingly. The project bridges legislative procedure and software engineering, an already-delicate overlap, and AI hallucinations put its integrity at risk. I only use AI to help code when I know what I want it to do and what the output should look like, which is valuable as a solo developer working on this in my spare time. These are small, surgical changes that stand on [over a year of developing the code](/updates/beacon-hill-compliance-tracker-v2) and [documenting the changes](/changes).

## Developing the site

I am not a web developer by trade, so this is the area where I leaned the hardest on AI. I created my own mock-ups of the site, dictated which links and visuals go where, and drafted the copy myself. I also chose the technology stack. I then used AI to write the actual display code. Without it, the site would be much slower, less cohesive, and difficult to maintain.

_(I know this because the version of the site that ran from October 2025 to November 2026 was all three.)_

## Communications

I write 100% of the text on the site and official channels, such as email and social media. I've experimented with the project's voice throughout its existence, so sometimes it's adopted a more casual cadence, and other times, I've written about it more like technical documentation. At work, I encounter AI writing a lot, so sometimes I catch myself using telltale phrases and sentence patterns that resemble AI. However, I tend to find AI writing inauthentic and prone to overstating confidence, both of which are severely detrimental for a project like this, so I've steered away from it.

## Checking the work

This is one other area where I've made extensive use of AI. I perform manual spot-checks all the time, but it's time-consuming and requires my full attention. I can tell an AI agent to pick 100 bills at random, predict their alignment with the rules by comparing the raw output against the verbatim text, then create a report flagging edge cases and ambiguities. I still scrutinize the findings, and all changes still go through me, but it's helped me improve accuracy at a far faster rate than any human could.

## In conclusion

AI is never used to evaluate a bill or committee. All design decisions, communications, and ideas are mine (or in collaboration with other humans). AI work is only used when the end product can be verified against an expected result: scoped code snippets, building the display, and auditing the results.