"""Competition presets from the supplied Builder Loft hackathon rules."""

from hackjudge.core import DEFAULT_CRITERIA, Competition

SESSION_NAMES = (
    "Agent Dash",
    "Prompt and Circumstance",
    "Ship It Before Dinner",
    "The Scramble",
)
SESSION_DATES = ("November 30", "December 1", "December 2", "December 3")
BUILD_BRIEFS = (
    "Build a working Strands Agents agent that does one useful thing in 60 minutes.",
    "Build a fun, single-purpose app on Amazon Bedrock in 60 minutes.",
    "Build and deploy a live app in 60 minutes with the AWS services specified for Day 3.",
    "Build any idea in 60 minutes using at least one AWS service.",
)
SOURCE_REQUIREMENTS = (
    "The agent uses Strands Agents to implement one useful task.",
    "The app code calls at least one model on Amazon Bedrock and implements one clear purpose.",
    "",
    "The project implementation uses at least one AWS service.",
)
DEMO_CHECKS = (
    "Witness the Strands Agents agent complete one useful task from start to finish in a live demo.",
    "Witness the single-purpose app do one clear thing in a live demo and verify that it calls at least one Amazon Bedrock model.",
    "Verify the app was built and deployed with the AWS services specified for Day 3. The supplied rules list those services as TBD. Verify that a public URL loaded and worked at the buzzer.",
    "Witness the build work in a live demo and verify that it uses at least one AWS service.",
)
ENTRY_CHECKS = (
    "Verify that every entrant is at least 18, has a builder.aws.com profile, and is a registered re:Invent 2026 attendee competing in person.",
    "Verify that no entrant is an employee of Amazon or its subsidiaries or affiliates, or an immediate family or household member of such an employee.",
    "Verify one entry per person or team for the session and a team size of no more than five.",
    "Verify that all building took place during the session, the build met the 60-minute challenge, and the project was submitted before the buzzer.",
    "Check submission rights and the event restrictions on illegal, infringing, offensive, or harmful submissions.",
)


def session_competition(day: int) -> Competition:
    index = day - 1
    weights = (30, 20, 20, 30) if day == 4 else (25, 25, 25, 25)
    requirement = SOURCE_REQUIREMENTS[index]
    return Competition(
        name=f"AWS re:Invent 2026 · {SESSION_NAMES[index]}",
        description=f"Day {day} · {SESSION_DATES[index]}, 2026 · "
                    f"3:45–5:00 PM Pacific · Caesars Forum, Content Hub, Forum 118–125. {BUILD_BRIEFS[index]}",
        requirements=(requirement,) if requirement else (),
        organizer_checks=(*ENTRY_CHECKS, DEMO_CHECKS[index]),
        criteria=tuple(
            criterion.model_copy(update={"weight": weight})
            for criterion, weight in zip(DEFAULT_CRITERIA, weights)
        ),
    )
