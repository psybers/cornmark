import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import {
  FieldErrorSummary,
  FieldErrors,
  fieldErrorProps,
  partitionFieldErrors,
} from "./formErrors";

describe("form error primitives", () => {
  it("partitions rendered field errors from non-rendered API fields", () => {
    expect(
      partitionFieldErrors(
        {
          name: ["This field is required."],
          non_field_errors: ["Use a different value."],
        },
        { name: { id: "course-name", label: "Course name" } },
      ),
    ).toEqual({
      known: { name: ["This field is required."] },
      unknown: ["non_field_errors: Use a different value."],
    });
  });

  it("associates errors while preserving existing descriptions", () => {
    expect(
      fieldErrorProps("course-name", ["Enter a name."], "course-name-help"),
    ).toEqual({
      "aria-invalid": true,
      "aria-describedby": "course-name-help course-name-error",
    });
    expect(fieldErrorProps("course-name", undefined, "course-name-help")).toEqual({
      "aria-describedby": "course-name-help",
    });
    expect(fieldErrorProps("course-name", [])).toEqual({});
  });

  it("renders adjacent field errors with the matching description id", () => {
    render(<FieldErrors id="course-name" messages={["Enter a name."]} />);
    const error = screen.getByRole("alert");
    expect(error).toHaveAttribute("id", "course-name-error");
    expect(error).toHaveTextContent("Enter a name.");
  });

  it("focuses the summary and links move focus to invalid fields", async () => {
    const user = userEvent.setup();
    render(
      <div>
        <FieldErrorSummary
          errors={{ name: ["Enter a name."] }}
          targets={{ name: { id: "course-name", label: "Course name" } }}
        />
        <label htmlFor="course-name">Course name</label>
        <input id="course-name" />
      </div>,
    );

    const summary = screen.getByText("There is a problem with this form").parentElement;
    expect(summary).toHaveFocus();

    await user.click(screen.getByRole("link", { name: "Course name" }));
    expect(screen.getByLabelText("Course name")).toHaveFocus();
  });
});
