import type { Me } from "../auth";
import { ButtonLink, Card, Page } from "../components/ui";
import { ROLE } from "../words";

export function Home({ me }: { me: Me }) {
  return (
    <Page title={`Welcome, ${me.display_name}`}>
      <Card>
        <p>Role: {ROLE[me.role]}</p>
        <p className="mt-4">
          <ButtonLink look="main" to="/documents">
            See the documents
          </ButtonLink>
        </p>
      </Card>
    </Page>
  );
}
