import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import type { QuestionOut } from "@/lib/api/actions";
import { ChoiceCard } from "./choice-card";

function question(over: Partial<QuestionOut> = {}): QuestionOut {
  return {
    id: "q1",
    plan_id: "p1",
    prompt: "Which Alex?",
    options: [
      { id: "o1", label: "Alex Kim", detail: "alex@acme.io" },
      { id: "o2", label: "Alex Rivera", detail: "" },
    ],
    allow_custom: true,
    answer: null,
    answered_at: null,
    expires_at: new Date(Date.now() + 3_600_000).toISOString(),
    created_at: new Date().toISOString(),
    ...over,
  };
}

describe("ChoiceCard", () => {
  it("continues with the chosen option, its detail included", () => {
    const onAnswer = vi.fn();
    render(<ChoiceCard questions={[question()]} onAnswer={onAnswer} onSkip={vi.fn()} />);
    const go = screen.getByRole("button", { name: "Continue" });
    expect(go).toBeDisabled();
    fireEvent.click(screen.getByRole("radio", { name: /Alex Kim/ }));
    fireEvent.click(go);
    expect(onAnswer).toHaveBeenCalledWith(expect.objectContaining({ choiceIds: ["o1"], custom: null, text: "Alex Kim (alex@acme.io)" }));
  });

  it("takes a free answer instead of an option", () => {
    const onAnswer = vi.fn();
    render(<ChoiceCard questions={[question()]} onAnswer={onAnswer} onSkip={vi.fn()} />);
    fireEvent.change(screen.getByRole("textbox", { name: "Something else" }), { target: { value: "Alex from finance" } });
    fireEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(onAnswer).toHaveBeenCalledWith(expect.objectContaining({ choiceIds: [], custom: "Alex from finance" }));
  });

  it("picks with number keys, continues with Enter and skips with Escape", () => {
    const onAnswer = vi.fn();
    const onSkip = vi.fn();
    render(<ChoiceCard questions={[question()]} onAnswer={onAnswer} onSkip={onSkip} />);
    const card = screen.getByRole("group", { name: "Which Alex?" });
    fireEvent.keyDown(card, { key: "2" });
    fireEvent.keyDown(card, { key: "Enter" });
    expect(onAnswer).toHaveBeenCalledWith(expect.objectContaining({ choiceIds: ["o2"] }));
    fireEvent.keyDown(card, { key: "Escape" });
    expect(onSkip).toHaveBeenCalled();
  });

  it("hides answered questions and pages through open ones", () => {
    const second = question({ id: "q2", prompt: "Which day?" });
    const done = question({ id: "q3", prompt: "Answered", answered_at: new Date().toISOString() });
    render(<ChoiceCard questions={[question(), second, done]} onAnswer={vi.fn()} onSkip={vi.fn()} />);
    expect(screen.getByText("1/2")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Next question" }));
    expect(screen.getByRole("group", { name: "Which day?" })).toBeInTheDocument();
    expect(screen.queryByText("Answered")).toBeNull();
  });

  it("offers no free answer when the agent didn't allow one", () => {
    render(<ChoiceCard questions={[question({ allow_custom: false })]} onAnswer={vi.fn()} onSkip={vi.fn()} />);
    expect(screen.queryByRole("textbox")).toBeNull();
  });
});
