) &
ecf_register_group "$!"
# The OR list belongs on wait, never on the business invocation.
wait "$ecf_child" || ( exit $? )
ecf_release_group
