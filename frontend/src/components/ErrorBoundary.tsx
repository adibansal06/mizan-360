import { useQueryClient } from "@tanstack/react-query";
import { Component, type ReactNode } from "react";
import { ErrorState } from "./states";

/** `resetKey` changes when the user moves to another page, which clears the error. */
type Props = { resetKey: string; children: ReactNode };
type State = { crashed: boolean };

/** Shows the error state instead of a blank screen when something inside it crashes. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { crashed: false };

  static getDerivedStateFromError(): State {
    return { crashed: true };
  }

  componentDidUpdate(before: Props, stateBefore: State) {
    // Only an error from before the move: if the new page is the one that crashed, it stays.
    if (stateBefore.crashed && before.resetKey !== this.props.resetKey) this.reset();
  }

  reset = () => this.setState({ crashed: false });

  render() {
    return this.state.crashed ? <Crashed onRetry={this.reset} /> : this.props.children;
  }
}

/** Isn't given the exception, because its text could hold anything. */
function Crashed({ onRetry }: { onRetry: () => void }) {
  const queryClient = useQueryClient();
  return (
    <ErrorState
      onRetry={() => {
        // The crashed page's data may be what broke it, so load it again.
        queryClient.removeQueries({ type: "inactive" });
        onRetry();
      }}
    />
  );
}
