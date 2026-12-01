# Synthetic sample inputs

The repository starts with a fictional student profile. The sample is deliberately small and contains no real student or participant data.

## Availability change

> I cannot study on Wednesday, 21 October 2026, from 7 pm to 10 pm. This is only for that date.

Expected routing: the interactive planner may use the optional language model or its narrow local rule to identify a one-date availability change. Python then checks the literal date and time range before generating any repair options.

## New task clarification

> Add a new analytics assignment.

Expected routing: the local clarification rule asks for missing information such as the deadline and estimated work hours. It does not invent those values.

## Course-day preference

> For AI101, I would prefer to study on Monday and Friday.

Expected routing: the local preference rule creates a preview. The preference is stored only after a separate user approval and does not silently rewrite the approved plan.
