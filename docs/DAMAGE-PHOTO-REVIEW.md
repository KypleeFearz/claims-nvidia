# Damage photo review (issue #25): architecture proposal and offline rules

**State: a proposal and a prototype. It is not a feature of the application.** Nothing in the application calls this code. It gives no fraud signal, no points and no routing change. How well a vision model sees damage has **not been measured**. Issue #25 is not complete.

## 1. Purpose

A customer says what happened and sends photos of the damage. The claims handler needs two answers:

1. What does each photo show?
2. Does it fit what the customer said?

The review does not say who caused the damage, when it happened or whether the claim is true. It never rejects, pays or clears a claim. It never shows the customer a doubt.

## 2. What exists and what does not

| Label | Meaning |
|---|---|
| **Existing** | In the application today |
| **Prototype** | Offline code, tested with invented observations. No application code calls it |
| **Proposed** | A design. There is no code |

| Part | State |
|---|---|
| Upload of one file per request, the usual checks, the routing, the handler desk | Existing |
| Questions per cause in the first notice of loss | Existing |
| C004 in the table of signals, with 20 points | Existing as a table row only: no code gives it |
| Vocabulary for what is visible in one photo (`photo_observation.py`) | Prototype, in this repository |
| Comparison of one statement with all photos (`photo_comparison.py`) | Prototype, in this repository |
| Fixed sentences for the handler (`photo_explanation.py`) | Prototype, in this repository |
| Follow-up rounds per statement | Prototype, a local simulation, not in this repository |
| A model request that describes a damage photo | Not measured, not in this repository |
| Structured input: dynamic form, dropdowns, multiple selections | Proposed |
| Suggestions of a language model for that form | Proposed |
| Several photos in one response, the follow-up screen | Proposed |
| C004 shadow scoring | Proposed |

The code is in `backend/app/checks/`, the tests are in `backend/tests/test_photo_comparison.py`.

## 3. Overview

The border shows the state: a thick line is existing, a normal line is a prototype, a dashed line is proposed.

```mermaid
flowchart TD
    START(["START<br/>customer reports property damage"]) --> FORM
    FORM["Dynamic form<br/>dropdowns and multiple selections<br/>PROPOSED"] --> CONFIRM
    FORM -.->|"optional: free text"| LLM["Language model suggests entries<br/>PROPOSED"]
    LLM -.->|"suggestions only"| CONFIRM
    CONFIRM["Customer confirms<br/>statements and one or more photos<br/>PROPOSED"]
    CONFIRM -->|"photos only"| OBSERVE["Vision model describes each photo alone<br/>it never gets the statements<br/>NOT MEASURED"]
    CONFIRM -->|"statements only"| COMPARE
    OBSERVE -->|"observations"| COMPARE["Plain code compares each statement<br/>with all observations<br/>PROTOTYPE"]
    OBSERVE -->|"still no answer<br/>after our own retries"| HUMAN
    COMPARE -->|"consistent"| ALL{"Is every statement<br/>settled?"}
    COMPARE -->|"inconclusive"| HELP{"Can new evidence help,<br/>and is the round unused?"}
    COMPARE -->|"not visually<br/>assessable"| OTHER["Suggest other evidence<br/>PROPOSED"]
    COMPARE -->|"inconsistent"| SHADOW["C004 shadow record<br/>20 hypothetical points, not used<br/>PROPOSED"]
    HELP -->|"yes"| ASK["One optional request<br/>for this statement<br/>PROTOTYPE"]
    HELP -->|"no"| HUMAN
    ASK -->|"customer answers"| CONFIRM
    ASK -->|"customer skips"| HUMAN
    ALL -->|"no: the open ones"| HUMAN
    OTHER --> HUMAN
    SHADOW --> HUMAN
    ALL -->|"yes"| DONE(["END: photo review complete<br/>usual checks and routing continue"])
    HUMAN(["END: human review<br/>a handler sees the photos<br/>and the open points, and decides"])

    classDef existing stroke-width:4px
    classDef proposed stroke-dasharray:6 4
    class START,DONE,HUMAN existing
    class FORM,LLM,CONFIRM,OBSERVE,OTHER,SHADOW proposed
```

- **The two ends are ends of the photo review, not of the claim.** After both of them the claim continues.
- **"Photo review complete" is no approval.** Every other check runs as before. In the first version a photo would carry a low confidence, so the usual handler review stays also when everything is `consistent`.
- **The customer can always continue.** An open point never blocks the claim. A handler sees it.

## 4. Structured customer input (proposed)

The comparison needs single statements: an object, a part, a damage, a room. The application stores one free text and one word for the cause today.

- **A dynamic form.** The first choice decides the next fields: after "door" the form offers the leaf, the frame, the lock and the handle. Fixed values come from dropdowns. Several damages are a multiple selection. Each selection becomes its own statement.
- **Unknown is an answer.** "I do not know" and "not in the list" are always possible. A missing detail never becomes a guess.
- **Two questions about each photo:** what does it show, and when was it taken? Without these answers a contradiction is not possible (section 7).
- **Now or then.** "The window is broken" and "the window was broken" are different statements. The form asks which one is meant.

**A language model can help, and only help.** It can read the free text and suggest entries for the form. The customer sees each suggestion and confirms, changes or removes it. A suggestion that nobody confirmed is not a statement and is never compared. The form works without the model.

## 5. Independent image observation

- One request holds one image and a fixed question. **It holds no statement, no customer text, no file name and no other photo.** A model that knows the story could find what it expects.
- The answer has a closed vocabulary: the kind of image, the quality, the room, and for each visible part its condition, the kind of damage and how well it is visible.
- There is no word for a cause, a date, a person or an opinion. `uncertain`, `unclear`, `limited` and `unusable` are normal answers.
- An answer that breaks the contract is refused as a whole. Half an answer could hide the damage.
- **Text in a picture is untrusted.** The contract has no field for a decision. The one free text, a note, is for a person: no code reads it.
- A clean copy without metadata goes to the model. The original stays unchanged.

## 6. What a photo can say about a statement

A photo shows one moment. So each part of a statement has a class, and only the first class can be compared.

| Class | Example | What one photo can do |
|---|---|---|
| **Static** | "The lock is broken", "a stain on the ceiling" | Support it. Contradict it only under the conditions of section 7 |
| **Dynamic** | "The hose leaks", "the window does not close" | Show a trace, for example liquid. It neither proves nor excludes the behaviour |
| **Temporal** | "since Monday", "for two weeks" | Nothing. A photo shows no duration |
| **Causal** | "because of the storm", "a burglary" | Nothing on its own |

Events, values and owners are not visible either.

- **No visible drop is not "no leak".** One dry photo does not show that a hose never leaks.
- **Liquid is not dripping.** Visible liquid is reported as visible liquid, not as an active leak.

## 7. Deterministic comparison (prototype)

Plain code compares one statement with all observations. The same input always gives the same result.

| Result | Meaning |
|---|---|
| `consistent` | One photo shows every part of the statement. It proves no cause |
| `inconsistent` | A clear view shows a state that excludes the statement |
| `inconclusive` | Not shown, not clear, photos disagree, or a part of the statement is open |
| `not_visually_assessable` | No photo can show it |
| no result | No photo could be processed. This is a technical failure, not a comparison |

**A contradiction needs all of these.** If one is missing, the result is `inconclusive`.

1. The customer said that this photo shows this object, and only one object of its kind is visible.
2. The named part is visible as a whole, clearly, and without damage.
3. The photo is from after the incident, and the statement is about the present state.
4. The damage is of a kind that stays: broken, detached or burnt. A stain or liquid can be gone.
5. Nothing is open: no other sign of damage, no unread photo, no detail that nobody compared.

For "it was not damaged", a clear view of lasting damage is the contradiction, under the same conditions 1, 3 and 5.

Nothing of this is assumed. Without an answer of the customer the value is "unknown", and unknown never leads to a contradiction. The code adds no explanation of its own, such as a repair.

### Partial visual support

A photo can support one part of a statement and leave another part open. The result is then `inconclusive`, and a second field, the coverage, says `partial`. For "a grey stain on the ceiling above the shelf" the handler reads:

> A visible stain on the ceiling is consistent with the reported damage. Its colour (grey) and position (above the shelf) could not be verified.

These sentences come from fixed rules, with no second model request.

## 8. Several photos in one response

- **One response can hold several photos.** The customer adds and removes them before the confirmation. No model reads a photo before that. The highest number is an open decision.
- **All photos count, without votes.** Two photos do not win against one. The order does not matter, and a duplicate adds nothing.
- **Photos that disagree go to a person.**
- **Two halves are not a whole.** The code does not join two photos to complete one statement.
- **An unread photo removes a contradiction**, because it could show the damage.

## 9. One optional follow-up round per unresolved statement

The limit counts rounds, not photos. A round belongs to one statement.

```mermaid
stateDiagram-v2
    [*] --> Open: statement is not settled
    Open --> Requested: asked once
    Open --> HumanReview: no evidence would help
    Requested --> Requested: failed upload, tried again
    Requested --> Compared: customer answers, with one or more photos
    Requested --> HumanReview: customer skips or submits the claim
    Compared --> Settled: now clear
    Compared --> HumanReview: still open or contradicted
    Settled --> [*]
    HumanReview --> [*]
```

1. The request is optional. "Continue without it" is always there.
2. An answer uses the round of its own statement only. A request for another statement stays open.
3. A failed upload uses nothing.
4. A statement that is still open after its round goes to a person. It is not asked again, so there is no loop.
5. A contradiction asks the customer nothing. A person looks at it.

The local simulation counts one round per statement **and kind of answer** (photo, clarification, document). The proposal is stricter: one round per statement that asks for everything together.

When no photo can show a fact, the request can suggest other evidence, for example a police report or a receipt. A suggestion does not change the required documents of the claim.

## 10. Human review

A person looks when a clear contradiction exists, photos disagree, a statement stays open, or no photo could be processed. The handler sees for each statement the words of the customer, the result, what is supported, what is open, and the original photo. The result is a hint. The decision stays with the person.

The customer reads the same neutral message in every case.

## 11. C004 as shadow scoring (proposed)

C004 is in the signal table with 20 points, and no code gives it. The proposal is to **measure it before it counts**.

- **When.** Only for a result `inconsistent`. At most one record per claim. An open point, a missing photo or a failure never gives one.
- **What.** A record that says: "C004 would have added 20 points". The 20 points are hypothetical.
- **Where.** In an evaluation record apart from the claim. The points are not in the score, the outcome, the fraud report, the handler view or the customer view.
- **Why shadow.** A score of 20 already sends a claim to a handler, and 60 sends it to an investigation. One wrong observation could move an honest customer.
- **Then.** A person marks each record as right or wrong. The owner of the project decides with these numbers: no points, 20 points, or another value.

The prototype code writes no such record.

## 12. Technical failures

| Failure | What happens |
|---|---|
| The upload fails | The customer sees it and tries again. No round is used |
| The model gives no answer, a cut answer or an invalid one | Our side tries again. The customer is not asked |
| One of several photos failed | The others are compared. A contradiction is not kept |
| Every photo failed | No result. A person looks |

A failure is never shown as a doubt about the customer.

## 13. What the application needs first

| Gap | Today |
|---|---|
| Single statements with object, part and damage | One free text and one word for the cause |
| What a photo shows and when it was taken | Not asked |
| A stored observation | The Omni reader gives the type of a damage photo only |
| Recognition of a damage photo | In the measurement of issue #21, 33 of 36 readings of the mock drawings gave `unknown`. They are drawings, not photographs |
| Several files in one response | One file per request, and each upload starts an agent turn |
| A clean copy for the model | The file is sent as it is |

## 14. Verified and not verified

| Claim | Basis |
|---|---|
| The comparison and the sentences follow the rules of this document | Unit tests with invented observations |
| A model sees damage in a photo correctly | **Not measured** |
| The rules are useful on real customer photos | **Not measured** |
| The flow works in `local`, `nim` or `sandbox` mode | **Not built** |

Passing unit tests say nothing about the quality of a model.

## 15. Open decisions

1. Does the first notice get the structured form, and who owns its vocabulary?
2. After a contradiction for one statement, do the requests for other statements go on?
3. How many photos can one response hold? Each different photo costs at least one model request.
4. Where does the shadow record live, and who marks it?
5. How many correct and wrong shadow records are enough for a decision about C004?
6. The vocabulary has no size, no number and no missing object. Is that acceptable for a first version, if the handler reads what was not compared?
