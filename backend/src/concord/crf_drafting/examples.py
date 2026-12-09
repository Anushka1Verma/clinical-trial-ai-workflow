"""Structural summaries of ten publicly posted, blank case report forms."""

TIME_WORKBOOK = (
    "https://biolincc.nhlbi.nih.gov/media/studies/cctrn_time/TIME_Case_Report_Forms.pdf"
    "?link_time=2025-08-19_06%3A24%3A39.904388"
)

EXAMPLES = (
    {
        "id": "TIME-CNB021",
        "form": "TIME baseline laboratory tests",
        "url": TIME_WORKBOOK,
        "structure": "Study and visit identifiers, collection timestamp, and a matrix of tests, "
        "results and units. Keep date and time separate from the numeric result.",
    },
    {
        "id": "TIME-CNB022",
        "form": "TIME follow-up laboratory tests",
        "url": TIME_WORKBOOK,
        "structure": "A visit-specific heading above a repeatable results grid. "
        "Keep the follow-up visit visible when the same test appears on multiple forms.",
    },
    {
        "id": "TIME-CNB001",
        "form": "TIME eligibility",
        "url": TIME_WORKBOOK,
        "structure": "Separate inclusion and exclusion checks. Provide one response per criterion "
        "and a distinct overall eligibility determination when the study calls for it.",
    },
    {
        "id": "TIME-CNB099",
        "form": "TIME screening and demographics",
        "url": TIME_WORKBOOK,
        "structure": "Screening context and study identifier precede the questions. "
        "Use single-choice or multiple-choice controls according to the question.",
    },
    {
        "id": "TIME-CNB005",
        "form": "TIME physical exam",
        "url": TIME_WORKBOOK,
        "structure": "Group vital signs together with units next to numeric blanks. "
        "Use a separate findings grid and provide room to describe abnormal findings.",
    },
    {
        "id": "TIME-CNB011",
        "form": "TIME medication list",
        "url": TIME_WORKBOOK,
        "structure": "A repeating medication table with a separate completion date. "
        "Keep repeated entries distinct so each can be reviewed independently.",
    },
    {
        "id": "TIME-CNB012",
        "form": "TIME medication allergies",
        "url": TIME_WORKBOOK,
        "structure": "Record allergy status with a controlled response and a separate "
        "space to specify an allergy when applicable.",
    },
    {
        "id": "TIME-CNB024",
        "form": "TIME electrocardiogram",
        "url": TIME_WORKBOOK,
        "structure": "Keep assessment timing and study identification with the ECG form. "
        "Present measurements in a dedicated form apart from the lab panel.",
    },
    {
        "id": "BMTCTN0402-RSF",
        "form": "BMT CTN 0402 research sample",
        "url": "https://biolincc.nhlb.nih.gov/media/studies/bmtctn0402/Case_Report_Forms.pdf"
        "?link_time=2026-02-17_02%3A36%3A01.840911#page=58",
        "structure": "Visit and segment identifiers, separate consent questions by role, "
        "separate date fields, and a comments area.",
    },
    {
        "id": "NIH-NCI-SCREENING",
        "form": "NIH CDE repository screening CRF",
        "url": "https://cde.nlm.nih.gov/formView?tinyId=mkB2djBsMz",
        "structure": "Separate the screening outcome from the reason screening failed. "
        "Keep the disposition and its explanatory detail distinct.",
    },
)
