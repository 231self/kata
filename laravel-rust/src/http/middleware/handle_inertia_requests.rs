use laravel::inertia::{self, Props, RootPage, props};
use laravel::prelude::*;
use laravel::view::Html;

pub struct HandleInertiaRequests;

impl inertia::Middleware for HandleInertiaRequests {
    async fn share(&self, request: &Request) -> laravel::Result<Props> {
        Ok(props! {
            name => laravel::config().app.name.clone(),
            status => request.session().ok().and_then(|session| session.get::<String>("status")),
        })
    }

    fn root_view(&self, page: &RootPage<'_>) -> laravel::Result<Html> {
        crate::assets::root_view(page)
    }

    fn version(&self) -> Option<String> {
        Some(crate::assets::manifest_version().to_owned())
    }

    fn error_page(&self) -> Option<&str> {
        Some("Error")
    }
}
