use crate::routes::{api::fail, runs::document};
use crate::workflows::delivery::bugfix;
use laravel::{prelude::*, routing::Params};
use tokio::sync::Semaphore;

static SLOTS: Semaphore = Semaphore::const_new(2);

#[laravel::input]
// Operator authentication is enforced by the global middleware.
#[validate(anyone)]
pub struct Suggestion {
    #[validate(required, max_length(64))]
    runner: String,
}

pub async fn store(Params(id): Params<String>, Valid(form): Valid<Suggestion>) -> Response {
    let parent = match document(&id).await {
        Ok(Some(run)) => run,
        Ok(None) => return fail(404, "Unknown run"),
        Err(e) => return e,
    };
    let Ok(permit) = SLOTS.try_acquire() else {
        return fail(429, "Suggestion runners are busy");
    };
    match tokio::task::spawn_blocking(move || {
        let _permit = permit;
        bugfix::suggest(&parent, &form.runner)
    })
    .await
    {
        Ok(Ok(fields)) => Json(fields).into_response(),
        Ok(Err(e)) => fail(409, e),
        Err(_) => fail(502, "Cannot suggest a Bugfix"),
    }
}
