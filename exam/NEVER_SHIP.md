# Hidden exam — never ship to the run box

This folder holds hidden exam content. It is added later.

Rules:
- Never copy `exam/` onto the run box during a build.
- Never bake `exam/` into the Docker image.
- The model can read any file on the run box with bash.
- The exam runner copies the exam in only after the build phase ends.
