# Declaration of AI Use

In alignment with the Technical University of Munich's (TUM) AI Strategy and guidelines on good scientific practice,
this document records the author's usage of generative AI tools to maximise transparency over the research and thesis.

While AI is a powerful tool that can and should be used responsibly, its integration into scientific work requires clear
ethical boundaries. Guided by TUM's principles and the author's personal standards, AI usage in this thesis adheres to
the following criteria:

- **Legality & Intellectual Property:** Open-source licenses (MIT) and copyright headers for `mqt-qmap` and
  `ZAP` are preserved in all modified forks, with modifications documented and all external tools and literature
  properly cited.
- **Educational & Personal Good:** AI is employed to accelerate workflows and deepen subject understanding never to
  bypass critical thinking. Outputs are always read critically and verified against primary sources.
- **Reproducibility:** Tools are applied transparently to support reproducible, high-quality scientific work. To this
  end, all results are documented in the Jupyter notebook ([`Results.ipynb`](./Results.ipynb)), needing no additional
  code to verify.
- **Transparency:** In the spirit of open and accountable research, all generative AI assistance is carefully documented
  and disclosed below, alongside the precautions
  taken to uphold the standards of the Chair for Design Automation (CDA) and TUM.

*Note: All tools used are listed in [Tool References](#tool-references) at the end.*

## Research

During literature review, AI-assisted tools were used for paper discovery, citation exploration, and locating specific
technical details within existing publications:

- **Gemini:** Used for initial topic orientation and identifying relevant starting literature.
- **ResearchRabbit:** Used for citation-network exploration to uncover related works building on initial findings.
- **Consensus:** Used to search peer-reviewed literature for targeted architecture-specific and physics-related
  questions.

**Verification:** All claims, definitions, and technical details surfaced by these tools were cross-checked by reading
the corresponding sections of the primary publications directly; no AI-generated summaries were cited without
primary-source verification.

## Creative Process

Because creativity and design decisions form the core scientific contribution of this thesis, AI usage in this phase was
kept deliberately minimal and tightly bounded. Nearly all concepts and every final architectural and algorithmic
decision were made independently by the author.

Where used (**Google Gemini** and **Antigravity Agent**), assistance was restricted to acting as a critical sounding
board:

- **Prioritisation:** Weighing logical trade-offs among author-proposed candidate approaches to focus experimental
  effort on the most promising directions.
- **Critique & Angle Discovery:** Soliciting feedback on existing ideas to identify potential blind spots or
  stress-testing edge cases
  — treating responses as prompts for deeper independent investigation rather than ready-made
  solutions.

**Safeguard:** Decisions were never deferred to an AI's preference; every suggestion was evaluated strictly on the
merit of its arguments and validated through independent analysis and empirical testing.

## Code Generation and Verification

Because this is a Bachelor's thesis in Computer Science, delegating implementation to AI would undermine both the
scientific and educational purpose of the work. Accordingly, the vast majority of development time was spent writing the
codebase manually. This includes the core placement strategies, benchmarking pipeline, and supporting utilities; this
allowed the author to apply the software engineering fundamentals acquired throughout the three-year Bachelor's
programme and maintain direct control over how each component behaves.

Where used (**Google Gemini** and **Antigravity Agent**), AI assistance was restricted to the following roles:

- **Language & Syntax Exploration:** Since the author had limited prior exposure to Python, and C++ presents a broad,
  complex standard library, AI was consulted to explore language features, standard library utilities, and idiomatic
  best practices.
- **Debugging:** Used to diagnose compiler errors and subtle bugs—particularly in C++, where minor mistakes (e.g., a
  missing reference `&` or template mismatch) often produce verbose, opaque diagnostics.
- **Non-Core Glue & Setup Code:** For full transparency, AI was used more extensively in two narrow areas orthogonal to
  the thesis:
    1. **Shell scripts (`setup.sh`, `run.sh`):** Used to accelerate environment setup and execution automation rather
       than spending disproportionate time on Bash-specific edge cases unrelated to the thesis topic.
    2. **C++–Python bindings:** Used primarily as a learning aid and foundation for exposing C++ components to
       Python, an interoperability layer outside the author's prior background and unrelated to the research itself.

**Verification:** Even where AI was used extensively for setup scripts and bindings, significant effort was invested in
understanding the underlying mechanics (especially the C++–Python binding layer). All assisted code was reviewed line by
line before integration and validated through compilation, runtime assertions, and empirical benchmark checks.

## Writing

Academic writing balances the author's personal voice and stylistic preferences with the formal standards of the Chair
and university. In this context, AI (**Google Gemini**, **Antigravity Agent** and **Grammarly**) was used strictly as an editing and
language-refinement aid, never to generate content on its own initiative. All written sections followed a five-step
workflow:

1. The structure, scope, and core message of the section were defined by the author.
2. The first draft was written entirely by the author with no external AI input.
3. The draft was submitted to AI for critique, grammar checks, and phrasing alternatives.
4. The AI's suggestions were reviewed critically, and only changes that represented a genuine improvement in clarity or
   precision were adopted.
5. The revised text was re-read and edited again to preserve the author's stylistic voice and original intent.

**Reasoning:** Keeping the first draft completely human-authored ensures that AI never steers the argument or defines
the direction of the text. At the same time, even with a strong vocabulary, it is not always easy to recall the most
precise phrasing or be aware of established domain terminology. Using AI selectively allows the author to expand their
academic vocabulary by looking up and verifying unfamiliar terms it suggests, while retaining full creative control over
the final text.

## Visualisation

All figures and diagrams are first designed and sketched by hand by the author with no AI input. Where reproducing a
figure in TikZ (LaTeX) is deemed overly repetitive, AI (**Google Gemini** and **Antigravity Agent**) is sometimes used
to write the TikZ implementation.

This is a deliberate productivity choice: writing raw TikZ layouts can be a tedious, repetitive endeavour, and there is
little reason to forgo valuable research time on labour-intensive boilerplate that requires neither creativity nor
deeper domain reasoning.

**Verification:** Every generated figure is carefully inspected, refined where necessary, and verified against the
author's original design and thesis standards.

## Tool References

- [**Google Gemini**](https://gemini.google.com) — Google LLC.
- [**ResearchRabbit**](https://www.researchrabbit.ai) — ResearchRabbit Inc.
- [**Consensus**](https://consensus.app) — Consensus NLP Inc.
- **JetBrains PyCharm AI / Antigravity Agent** — IDE-integrated coding and writing assistant used during development and
  analysis.
- [**Grammarly**](https://www.grammarly.com/) – Superhuman Platform Inc.
